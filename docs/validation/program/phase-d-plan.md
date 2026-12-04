# Phase D / V3.0 个人 Agent 评测实验室 — 文件级实施计划（rev2.1，rev2 复审 APPROVE_WITH_FIXES 的 F-1..F-6 已落实）

分支 `feat/arena-v3-program`。基线：Gate C 终局 a5f929b，539 OK（R8 PASS-closure，gate-matrix.md:11 已登记）。依据 `docs/implementation/full-program/05-phase-d.md`（D01–D05 / D-T01–D-T13）。不做全网排行榜、训练模型、收费、共享私有数据；Production Race 与 Controlled Benchmark 严格区分；人工冻结真值为准，AI 自评不替代。

## 0. 现状与目标

- 现状：BA04 decisions（人工裁定 append-only）、BA05 post-run verification、证据锚点复核、usage 账本（六策略六入口）均已落地；无黄金集/Track/Trial/回归门禁、无可追溯指标、无历史战绩 Web 页、无报告导出。
- 目标：人工复核→黄金集（防泄漏）→Track 冻结基准→配对 trials→指标（可追溯、失败/未知如实）→历史画像（有边界）→报告/备份/删除重建→对照评测。
- 实施前置条件：Gate C 终局 SHA/套件数已登记 gate-matrix；Windows/真实模型/渲染 BLOCKED 留 Phase F。

## 1. 数据结构与 Schema（rev2 冻结）

### 1.1 OraclePoint（`schemas/oracle-point.schema.json`）
`point_id, case_version, claim（人工冻结原文）, granularity, required_evidence[], acceptable_variants[], split_merge_rules, counterexamples[], partial_credit_policy, provenance{decision_id, human_reviewer, confirmed_at}`。
- point_id 全局稳定且**内容不可变**：oracle 变更 → 新 case_version/oracle_version，point_id 不得换内容复用（spec §351）。
- provenance.human_reviewer 导出时脱敏（只留 id/alias，05:30）。

### 1.2 PointMapping（`schemas/point-mapping.schema.json`，新增）
`mapping_id, trial_id（生产 run 可空，用 run_id + 本场 ClaimGroup）, claim_id|claim_group_id, point_id, point_version, matcher_version, relation, rationale, confidence, human_status(confirmed|rejected|unresolved), decision_id`
- 多对多映射人工确认（05:19）；严格匹配数与待裁定数**并报**；unresolved 不计 TP、不计独有贡献（歧义单列，D-T06）。

### 1.3 GoldenCase（`schemas/golden-case.schema.json`）
`case_id, version, input_hash（= workspaces.content_input_hash 口径）, input_snapshot_ref（数据根下不可变 artifact，trial 可复现）, oracle_version, labels[]（追加不可变）, provenance, split(dev|holdout|cross_project), project_id|enterprise_id, task_family, time_bucket, near_duplicate_key, permissions, redaction_status`。
- cross_project：跨来源验证的合成案例，flagged provenance（05:17 隔离维度）。
- split 规则（05:17/D-T03）：**同 project_id 或同 task_family（时间窗 = 同一 calendar quarter）强制同 split；相同 near_duplicate_key → 强制同 split**；入库冲突 → 409 SPLIT_LEAK_RISK；禁止随机拆分；holdout case 不得进入 dev Track（Track 校验拒绝）；报告带 tier 标签（Tier2 未验证 → tier1_leak_risk）；cross_project 案例不进入 holdout 宣称。

### 1.4 Track（`schemas/track.schema.json`）
`track_id, version, case_refs:[{case_id, version, input_hash, oracle_version}]（版本钉死）, rubric_hash（canonical 冻结）, acceptance_hash, trial_policy{frozen_rules, budget, seed}, limits`。
- 冻结后不可变（编辑→新版本，hash 定义复用 planner canonical 口径）；`track_hash = sha256(canonical(track_id, version, case_refs, rubric_hash, acceptance_hash, trial_policy, limits))`；`oracle_version = sha256(canonical(sorted(point_id, case_version, point_content_hash)))`。

### 1.5 Trial（`schemas/trial.schema.json`）
`trial_id, track_version, case_id, config_fingerprint, environment{os, arch, python, hardware_class}, run_id, seed, observed_model, observed_cli_version, provider, effort, permissions, pack_ref, pack_hash, rubric_hash, oracle_version, status, failures[]（schema: {phase, reason, worker_slot}——缺失失败不得剔除，D-T04/05）, tier`。
- status 枚举：{completed, failed, timeout, blocked, absent, cancelled, crashed, incomplete}（由 run/attempt 事实映射）；D-T08 分母：超时/失败/缺席/取消按**全部适用尝试**（Track 内 eligible-for-attempt 的 trial）。
- `config_fingerprint = sha256(canonical(configured model/provider/effort, CLI+version, permissions, limits, strategy_budget, pack_ref+pack_hash, rubric_hash, acceptance_hash, oracle_version, environment))`——**排除任务内容**；plan_hash/policy_hash 另存引用；与 Track 冻结指纹不一致 → trial 标 non-comparable，不得静默入池（05:27）。
- seed 偏离 Track 冻结 seed 的 trial → 标 seed_deviation，不入配对比较。

### 1.6 权威存储与 tombstone（rev2 唯一方案，C-1）
- **权威真源 = 全局 catalog 事件流**（复用 `arena.runtime.events` 信封，`stream_id="catalog"`，visibility private，append-only + hash 链）+ **不可变版本化 artifacts**：`<root>/golden/{cases,oracle}/<id>/<version>/`、`<root>/tracks/<id>/<version>/`（0700/0600）。
- `storage/projection.py` 仅派生投影（INDEX_SCHEMA_VERSION 1→2 + rebuild_index）；docs/ 与 git 内**只允许脱敏报告**（ADR-001/R15：不共享私有数据；production Race 与 controlled benchmark 数据隔离）。
- catalog 事件：GOLDEN_CASE_IMPORTED/CONFIRMED/TOMBSTONED、TRACK_CREATED/TOMBSTONED、TRIAL_CREATED/TRIAL_TOMBSTONED（携记录 hash）、TRIAL_LINKED（幂等键 `trial:<trial_id>:<run_id>`）、RUN_TOMBSTONED（沿用 catalog.py:159 携 registration_hash）。TRIAL_LINKED 同时写 run 流（回链，供 D-T09 从权威流复算）与 catalog 流（按 track 发现）。
- 生命周期：trial 记录不可变、**不物理删除**（删除 → TRIAL_TOMBSTONED）；run 被 RUN_TOMBSTONED 后其 trial 标 `run_missing`，保留在分母并在报告标记（spec:362 历史冻结引用缺失明确标记；与“失败试验不得剔除”一致）。
- 落盘（rev2.1，F-5）：`<root>/tracks/<track_id>/<version>/track.json`（含 track_hash）、`.../trials/<trial_id>.json`（不可变）、`.../trials/<trial_id>/mappings.jsonl`（append-only）、`<root>/metrics/<metric_definition_version>.json`（快照）；重建/复算只读权威流与这些 artifacts。
- 删除：被 Track 引用的黄金集 → 409 GOLDEN_REFERENCED，除非 authorization_ref+确认（Track 标 broken，已跑 trial 保留并标引用缺失）；备份 = 全部权威流 + 引用 artifacts + hash 清单；恢复校验 hash 链、不复活 tombstone；重建测试 = 重建后投影 ≡ 删除前投影减 tombstoned（D-T12）。

## 2. D01 黄金集（`scripts/arena/benchmark/{golden,oracle,feedback}.py`）

- **两步门禁（rev2.1，D-T02）**：CLI/Web 均 propose（POST）→ confirm（POST `{redaction_confirmed, authorization_ref, oracle_version, oracle_reviewed_hash, reason}`）。**actor 不取自请求体**（自报字段不可信）：Web 仅接受经一次性码交换建立的交互会话；CLI `golden approve` 需 TTY + 显式 `--confirm --reason`，非交互（管道/Skill）→ 403 GOLDEN_UNAUTHORIZED；decision 记录 `channel`。逐项检查：actor=human 通道推导、reason 非空、provenance.source≠ai_self_eval、status≠unresolved、redaction_status=confirmed、authorization_ref 存在、oracle_reviewed_hash 与服务端当前 oracle_version 内容 hash 一致（不一致 → 409 GOLDEN_PENDING）。错误：403 GOLDEN_UNAUTHORIZED / 409 GOLDEN_PENDING / 422 GOLDEN_ENTRY_REFUSED（沿用 api-contract 前缀与 handle 契约）。人工无理由点击不得入库。
- **人工查看 oracle（rev2.1）**：CLI `golden show <case_id> --version`（TTY）与 `GET /api/v1/golden-cases/{id}/oracle`（会话授权，写 ORACLE_VIEWED 审计事件；holdout 且 Tier2 未验证时带 tier1_leak_risk 标识）；确认前所见内容经 oracle_reviewed_hash 绑定。
- 人工修订/补充/驳回 → 追加 decision（原冻结 AI 评分不变，D-T01）；四类（审计、合同、代码、文档）首批建议 5–10 典型+反例，数量不足如实标不足（05:19）。
- 防泄漏分割（§1.3 规则 + D-T03）；pack `golden-cases/` 导入走同一门禁。
- feedback：人工回流 →脱敏→版本/分割；AI 自评/未决不自动纳入。

## 3. D02 Track/Trials/回归（`scripts/arena/benchmark/{track,trials,regression}.py`）

- track：创建（case_refs/rubric/acceptance/trial_policy 冻结）→ trials（冻结规则/预算，建议 ≥3 按预算，seed 冻结）。
- trials：run 注册进 catalog 并加入请求会话授权集；run 流写 TRIAL_LINKED + manifest trial_ref；observed model/env/seed/失败完整（D-T04）。
- regression：新版本对旧 case 回归门禁——不改 oracle、不删样本；配对差异与门禁如实记录（D-T05）。

## 4. D03 指标（`scripts/arena/benchmark/metrics.py` + projector）

指标公式（报告携带 metric_definition_version）：
- precision=TP/(TP+FP) 否则 N/A；recall=TP/(TP+FN)；TP/FP 按 point 去重（05:22）；FP 计数单位事前冻结；歧义未决单列。
- 独有有效贡献 = 单候选独有已验证 point（生产用本场确认 ClaimGroup）/ 本场验证通过去重总数——绝对数与分母同展（05:23）。
- evidence support = 支持主张/已核验主张/全部主张同展；独立验收率、超时/失败/缺席/取消按全部适用尝试（D-T08 正确分母，无 0 元/胜率幻觉）。
- 胜率仅同类型同规则正式可排名比赛；平局/PARTIAL_QUORUM/不排名单列；Review/Team 不计入。
- 人工改判率、采纳率、复核耗时、重大误报/漏报；自动导出 ≠ 采纳（05:26）。
- observed/configured/requested、CLI 版本、provider/effort、权限、pack/rubric/oracle 版本、实际/估计/unknown 用量；样本数、覆盖率、均值/方差、配对差异、适用置信区间；低样本不宣称显著；未知成本不按 0（05:27）。
- **按 cohort(production|track) 分列**；旧 V1 run 缺失字段标 legacy，不混入新统计（05:17）；趋势告警标不确定性，小样本不宣称降智（05:28）；不做跨领域统一 ELO。
- 指标公式与 SQL/计算可独立复算（D-T09）。

## 5. D04 Web 历史战绩（七页决策：(b) 移交 Phase F F10）

- 本阶段交付：历史页（战绩、趋势、Pareto、场景画像/推荐）与任务/评审页内嵌的 Track/黄金集信息区块；**七页最终完整（#/evidence、#/delivery、#/agents、#/packs）显式移交 Phase F F10**（05:30 与 06-final-integration.md:18 对齐），从本计划删除该工作量。
- 历史页：样本量/版本/质量/成本/耗时和未知覆盖可见（D-T10）；冷启动/混合变量/样本不足 → 推荐有边界（D-T11）；不做跨领域统一 ELO。

## 6. D05 报告/备份/对照（`scripts/arena/benchmark/{reports,backup}.py`）

- 报告导出（脱敏指标、证据来源及口径；human_reviewer 脱敏）；备份/删除/重建（tombstone，权威 hash 不变，索引语义一致，D-T12）。
- 对照评测（D-T13，rev2.1 臂定义）：单 Agent = strategy direct；V1 = 基线 `2a441d3` 旧版 worktree 产出的 run（legacy 格式只读接入）或明确标“V1 等效配置”且不宣称 V1；V3 = 六策略配置。fake CLI 下旧版臂不可产出 → 该臂 BLOCKED，不伪造；**真实模型与人工复核部分按 D30 授权**，操作员未确认的复核结果 → BLOCKED/PARTIAL。

## 7. API（沿用 A 契约，`api-contract.md` 增 Phase D 节）

- POST/GET /api/v1/golden-cases（授权、版本、两步入库）；POST /api/v1/golden-cases/{id}/confirm；POST/GET /api/v1/tracks；POST /api/v1/tracks/{id}/trials（冻结规则/预算）；GET /api/v1/history/metrics、/history/recommendations、/history/reports；POST /api/v1/golden/{id}/tombstone。用户确认删除/备份；幂等（create_key/key）、权限（session/CSRF/Origin）、错误码沿用 A。

## 8. 测试与验收矩阵（rev2，I-1/I-10）

| D-T | 测试文件 | RED 断言（修复前失败） |
|---|---|---|
| D-T01 | tests/integration/test_phase_d_golden.py | 人工修订后冻结 AI 评分不变（追加 decision） |
| D-T02 | 同上 + tests/security/test_web_d_contracts.py | 未授权/未脱敏/AI 自评/未决/无 reason → 403/409/422 拒绝；非交互 confirm 被拒；oracle_reviewed_hash 不匹配 → 409 |
| D-T03 | tests/unit/benchmark/test_golden_contracts.py（split 完整性用例集） | 同项目/族跨 split → 409 SPLIT_LEAK_RISK；holdout 入 dev Track 被拒；worker 工作区无 oracle 泄漏负例（复用 _scan_for_oracle_leak） |
| D-T04 | tests/integration/test_phase_d_trials.py | seed/规则/环境冻结；失败 trial 完整保留（缺失失败不得剔除） |
| D-T05 | tests/unit/benchmark/test_regression.py | 回归不改 oracle、不删失败样本；配对差异如实 |
| D-T06 | tests/unit/benchmark/test_point_mapping.py | 多对多映射 confirmed/unresolved；严格匹配与待裁定并报；unresolved 不计 TP/独有贡献 |
| D-T07 | tests/unit/benchmark/test_metrics.py | 空分母/无真值 → N/A；低样本 → insufficient_sample；拒绝虚假显著性 |
| D-T08 | 同上 | 未知模型/费用、平局、缺席、非排名策略按正确分母；无 0 元/胜率幻觉 |
| D-T09 | 同上 | 公式独立复算一致；人工采纳 ≠ 自动导出 |
| D-T10 | tests/security/test_web_d_contracts.py | 历史页渲染样本量/未知覆盖（fetch app.js 结构断言） |
| D-T11 | tests/unit/benchmark/test_recommendations.py | 冷启动/混合变量/样本不足推荐有边界 |
| D-T12 | tests/integration/test_phase_d_backup.py | tombstone 生效；被 Track 引用删除 → 409；恢复不复活；重建投影等价 |
| D-T13 | tests/e2e/test_phase_d_acceptance.py + 真实运行（D30 授权） | 对照评测完整回归无 P0/P1；人工复核未确认 → BLOCKED |

安全矩阵（test_web_d_contracts.py）：session/Origin/CSRF/跨会话；未授权 golden confirm/delete/backup；AI 自批拒绝；tombstone 后重导入拒绝。另保留 Windows/渲染 BLOCKED → Phase F。

## 9. 文件清单（rev2，I-1）

新建：`schemas/{oracle-point,point-mapping,golden-case,track,trial}.schema.json`；`scripts/arena/benchmark/{__init__,golden,oracle,feedback,track,trials,regression,metrics,reports,backup}.py`；`tests/unit/benchmark/*`、`tests/integration/test_phase_d_{golden,trials,backup}.py`、`tests/security/test_web_d_contracts.py`、`tests/e2e/test_phase_d_acceptance.py`。
修改：`scripts/arena/storage/{catalog,projection}.py`（catalog 流 + INDEX 2）、`scripts/arena/runtime/events.py`（catalog/TRIAL_*/ORACLE_VIEWED kinds + REQUIRES_IDEMPOTENCY）、`scripts/arena/manifest.py`（trial_ref）、`scripts/arena/web/app.py`（Phase D 路由 + 授权；会话授权复用 `sessions.grant_run`，auth.py 不需改）、`scripts/arena/web/static/{index.html,app.js,style.css}`（历史页 + 内嵌区块）、`scripts/arena.py`（CLI golden/tracks/history/approve/show）、`docs/validation/program/api-contract.md`（Phase D 节）、`docs/validation/phase-d/README.md`、`tests/security/test_web_pages.py`（历史页结构）。
- API 命名统一 `/api/v1/golden-cases/{id}/tombstone`；报告导出拆 GET 列表 + POST 导出（CSRF 写操作）；备份/恢复 **CLI-only**，不开放 Web 命令接口（api-contract 静态边界）；phase-d 注记：Track/黄金集 Web 区块落任务/评审页内嵌（05:30“模板/历史内”的偏差，F 阶段 #/packs 落地后归位），Phase D Web 对 Track/黄金集只读、变更走 CLI。

## 10. 风险边界

- holdout oracle 的 secrets 不入 git/docs/推送（只入私有数据根 artifacts）；泄漏负例随每个新工件。
- 指标口径变更 → 新 metric_definition_version，不静默改历史。
- 真实模型运行受 D30 预算与授权约束；Windows/渲染留 Phase F。

## 11. 纪律

- 先冻结验收口径再跑；无人工确认 oracle 时用已验证合成夹具并标业务真值不足，不伪造实证优势。
- docs/validation/phase-d/；Gate D 后自动进入最终整合 F。
