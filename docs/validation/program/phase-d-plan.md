# Phase D / V3.0 个人 Agent 评测实验室 — 文件级实施计划（rev1）

分支 `feat/arena-v3-program`。基线：Gate C 复审通过（代码级 P0/P1 闭环；真实模型/Windows/渲染 BLOCKED → Phase F）。依据 `docs/implementation/full-program/05-phase-d.md`（D01–D05 / D-T01–D-T13）。不做全网排行榜、训练模型、收费、共享私有数据；Production Race 与 Controlled Benchmark 严格区分；人工冻结真值为准，AI 自评不替代。

## 0. 现状与目标

- 现状：BA04 delivery decisions 已支持人工裁定（append-only）；BA05 post-run verification；证据锚点/复核已可用；usage 账本（actual/estimated/unknown）已落地；无黄金集/Track/Trial/回归门禁、无可追溯指标、无历史战绩 Web 页、无报告导出。
- 目标：人工复核→黄金集（防泄漏）→Track 冻结基准→配对 trials→指标（可追溯、失败/未知如实）→历史画像/推荐（有边界）→报告/备份/删除重建→对照评测。

## 1. 数据结构与 Schema（预审冻结）

### 1.1 OraclePoint（`schemas/oracle-point.schema.json`）
`point_id, case_version, claim（人工冻结原文）, granularity, required_evidence[], acceptable_variants[], split_merge_rules, counterexamples[], partial_credit_policy, provenance{decision_id, human_reviewer, confirmed_at}`。
- point_id 全局稳定（跨 trial 引用同一 point 去重）；claim 原文冻结，AI 评分不可改 point。

### 1.2 GoldenCase（`schemas/golden-case.schema.json`）
`case_id, version, input_hash（复用 workspaces.content_input_hash 口径）, oracle_version, labels[], provenance, split(dev|holdout|cross_project), permissions, redaction_status`。
- 进入黄金集的门禁（D-T02）：人工 confirmed oracle 版本留痕 + 脱敏确认 + 授权；未授权/未脱敏/AI 自评/未决一律拒绝（409 GOLDEN_ENTRY_REFUSED）。

### 1.3 Track（`schemas/track.schema.json`）
`track_id, version, case_refs[], rubric_hash, acceptance_hash, trial_policy{frozen_rules, budget, seed}, limits`。
- 冻结：caseRefs/rubric/acceptance/trial_policy 写入后不可变（编辑→新版本）；Track 是 Controlled Benchmark 的唯一入口。

### 1.4 Trial（`schemas/trial.schema.json`）
`trial_id, track_version, case_id, config_fingerprint（= plan_hash 口径）, run_id, seed, observed_model, environment, status, failures[]（缺失失败试验不得剔除）`。
- 同一 Track 三次以上 trials：case/规则/seed/环境/配置冻结；模型×CLI 同时变只评价组合（不声称单因素因果）。

### 1.5 权威 catalog + tombstone
- catalog 追加配置/版本（`docs/validation/program/golden-catalog.json` 或 SQLite 派生表仅作投影）；权威真源 = append-only 事件/文档文件。
- 删除 = tombstone（标记删除，权威 hash 不变）；恢复删除遵循 tombstone，不恢复已删除私有对象；关联黄金集明确授权处理。

## 2. D01 黄金集（`scripts/arena/benchmark/golden.py` + `oracle.py` + `feedback.py`）

- golden 入库命令（CLI `golden import/approve` + Web POST /golden-cases）：人工修订/补充/驳回 → 追加 decision（原冻结 AI 评分不变，D-T01）；进入门禁（D-T02）；防泄漏分割（D-T03：dev/holdout/cross_project 按项目/任务族/时间隔离；Tier1 不宣称严格隐藏）。
- 四类（审计、合同、代码、文档）首批典型+反例经人工确认；数量不足如实标不足，不造题/造真值。
- feedback：人工回流 →脱敏→版本/分割；AI 自评/未决不自动纳入。

## 3. D02 Track/Trials/回归（`scripts/arena/benchmark/{track,trials,regression}.py`）

- track：创建（冻结）→ 运行 trials（POST /tracks/{id}/trials：冻结规则/预算，重复试验建议 ≥3 按预算）。
- trials：run 关联记录（observed model/env/seed/失败完整）；缺失失败试验不得剔除（D-T04/D-T05）。
- regression：新版本对旧 case 回归门禁——不改 oracle、不删样本；配对差异与门禁如实记录（D-T05）。

## 4. D03 指标（`scripts/arena/benchmark/metrics.py` + projector）

- precision/recall 按人工冻结 point 去重；FP 计数单位事前冻结；无完整真值/分母 0 → N/A（D-T07）。
- 独有有效贡献（绝对数+分母）、evidence support（支持/已核验/全部主张）、独立验收率、超时/失败/缺席/取消按全部适用尝试（D-T08）。
- 胜率仅同类型同规则正式可排名比赛；平局/PARTIAL_QUORUM/不排名单列；Review/Team 不计入。
- observed/configured/requested、CLI 版本、provider/effort、权限、pack/rubric/oracle 版本、实际/估计/unknown 用量；低样本不宣称显著；未知成本不按 0。
- 指标公式与 SQL/计算可独立复算（D-T09）；人工采纳 ≠ 自动导出。
- 旧 V1 run 缺失字段 unknown，不混成新统计。

## 5. D04 Web 历史战绩（七页最终完整）

- 历史页（历史战绩、趋势、Pareto、场景画像/推荐）：样本量/版本/质量/成本/耗时和未知覆盖可见（D-T10）；冷启动/混合变量/样本不足 → 推荐有边界（D-T11）；不做跨领域统一 ELO。
- 七页最终完整：任务、评审、证据、交付、Agent、历史、模板；Track/黄金集在模板/历史内，不新增导航。

## 6. D05 报告/备份/对照（`scripts/arena/benchmark/{reports,backup}.py`）

- 报告导出（脱敏指标、证据来源及口径）；备份/删除重建（tombstone，权威 hash 不变，索引语义一致，D-T12）。
- 对照评测（D-T13）：单 Agent、V1、V3 固定用例配对对照，实际质量/耗时/费用/人工复核结果；完整回归无 P0/P1。

## 7. API（沿用 A 错误码；api-contract 增 Phase D 节）

- POST/GET /golden-cases（授权、版本）；POST/GET /tracks；POST /tracks/{id}/trials（冻结规则/预算）；GET /history/metrics、/recommendations、/reports；用户确认删除/备份。
- 幂等（create_key/key 口径）、权限（session/CSRF/Origin 沿用）、错误码与版本沿用 A。

## 8. 测试（tests/unit/benchmark + tests/integration）

- D-T01 人工修订→追加 decision，AI 评分不变；D-T02 未授权/未脱敏/AI自评/未决拒绝+oracle 留痕；D-T03 防泄漏分割；D-T04 trials 冻结+失败完整；D-T05 回归不改 oracle/不删样本；D-T06 point 去重/歧义单列/不跨 trial claim_id；D-T07 N/A/insufficient_sample；D-T08 正确分母分类无 0 元/胜率幻觉；D-T09 公式独立复算+人工采纳；D-T10 画像可见性；D-T11 推荐边界；D-T12 tombstone/重建；D-T13 对照评测（真实 API/Review/Race/Deep 已授权部分）。
- 预写 RED 失败样本先红后绿；Windows/渲染 BLOCKED 集中 Phase F。

## 9. 纪律

- 先冻结验收口径再跑；无人工确认 oracle 时用已验证合成夹具并标业务真值不足，不伪造实证优势。
- docs/validation/phase-d/；Gate D 后自动进入最终整合 F。
