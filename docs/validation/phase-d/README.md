# Phase D / V3.0 验证证据（2026-12-04）

## 实施链
- D01 golden（6353739；15 测试）：两步 confirm 门禁、split 完整性、tombstone、ORACLE_VIEWED 审计。
- D02 track（712adca；5 测试）：冻结、trial 指纹/失败保留、回归门禁。
- D03 metrics（2c3b3d0；10 测试）：公式/N-A/cohort/推荐边界。
- D04/D05（b77bda0；5 测试）：历史指标端点、报告脱敏、备份恢复。

## Gate D 首轮评审整改（9d90f83 + round-2 修正，596 OK）
评审 FAIL（10 P0 + 7 P1）后整改：
- metrics 公式按评审语义修正（TP=唯一确认点、FP=rejected 去重、recall 接 verified_points）；
- unique_contribution 仅计独占点；
- /history/metrics 与 export_report 接真实权威流聚合（不再是占位桩）；
- UI 指标按钮移出 hidden section（C 阶段教训）；
- confirm 复查 split/tombstone/已确认；show 支持 pending 预览 + tombstone 过滤；ORACLE_VIEWED 唯一键；
- link_trial_run 双流（run 流 + catalog 流）；events 幂等 kinds；
- track split 校验（holdout 禁入 dev Track）；trial case 成员校验；
- schemas track/trial 补齐；CLI tracks/history/backup；api-contract Phase D 节。

## D-T13 对照评测（fake CLI 合成部分）
- 单 Agent（direct）与 V3（六策略）固定用例配对：耗时（墙钟秒）与 usage cost_status（真实 usage.jsonl 经 load_usage 聚合）已由 tests/e2e/test_phase_d_acceptance.py 测量（合成夹具）；质量映射（黄金集 point）BLOCKED，无数据不冒充。
- V1 臂（基线 2a441d3 旧 worktree）：本环境不可产出 → **BLOCKED**（不伪造）。
- 真实模型与人工复核：操作员未确认 → **BLOCKED/PARTIAL**（D30：不以 AI 自评冒充）。

## Gate D 评审历程（2026-12-04 实况）

- round-1 FAIL（10 P0 + 7 P1）→ 9d90f83；round-2 FAIL（静默补丁轮）→ d437e1c；
  round-3/4 → 45f68ea；round-5（D30 最后一轮）→ 2f47024 + closure 2297c39。
- 终局口径（metrics TP/FP/FN，metric_definition_version 1.0）：cohort 级按
  point 去重——TP=任一候选确认的 point（每个 point 计一次）；FP=被拒 point；
  FN=确认集合之外的 verified oracle point；recall 分母=verified oracle points，
  恒 ≤1。无 verified_points 时 recall=N/A。
