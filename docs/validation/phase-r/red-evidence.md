# Phase R RED 证据（先失败后修复）

## R04（J01 P0，固定评分）

- 修复前 HEAD：`a13d195`（审核基准 5232758 的源码）。
- RED 命令：`PYTHONPATH=scripts python3 -m unittest tests.unit.review.test_phase_r_r04 -v`
- RED 结果（修复前）：`Ran 3 tests ... FAILED (failures=1, errors=2)`
  - `test_deep_without_real_judge_adapter_is_incomplete`：AssertionError:
    `Deep completed without any real judge source`（旧代码 fabricated `accuracy = 10*index` 后置 completed=True）。
  - `test_judge_scores_come_from_injected_source_with_provenance` / `test_scores_are_not_order_derived`：
    TypeError（`judge_evaluator` 参数不存在）。
- GREEN：修复后同命令 3 OK；受影响既有套件（bb_deep_review / bb_remediation / integration deep /
  web deep）42 OK。

## Gate R 整改轮 1（独立终审 FAIL → 修复，2026-12-04）

独立终审（magpie-reviewer）发现 3 Critical + 9 Important——绿测试掩盖的真实缺口。全部修复：

- **R10 Critical**：list_mappings/list_pending_review 曾扫描全部原始事件——已确认映射
  永远留在 pending 表。修复：`_active_projection` 按 mapping_id 折叠到最新状态后过滤。
  RED 回归：`test_confirmed_mapping_leaves_pending_table`、`test_superseded_leaves_confirmed_view`。
- **R11 Critical**：Web /history/metrics 仍走旧 metrics.snapshot；CLI --out 被忽略；
  pending-only 时 recall=0.0；trend 只查一维。修复：Web 接入 aggregation.evaluate（CLI/Web 同源）；
  --out 写报告；pending-only recall=None；trend 六维全要求。RED：test_cli_history_out_writes_report、
  test_trend_requires_all_dimensions。
- **R15 Critical**：app.js claims catch 里 append 在声明前（TDZ ReferenceError）。修复：
  append 声明前移。JS 语法检查通过。
- **R06 Important**：run_review budgets=None 读错 manifest 键。修复：review_budgets →
  config.review，缺键合并默认。
- **R08 Important**：arbitrate hash 不含裁定内容、版本文件可覆盖。修复：hash 绑定
  resolution+reason；版本工件不可覆盖（fail-closed）。RED：test_invalid_verdict_and_missing_reason_refused、
  test_version_artifact_is_immutable、test_hash_binds_verdict_and_reason。
- **R09 Important**：账本错误中途留下部分计费；wall 时钟重置；生产绕过 ledger_path。
  修复：全验证后变更；wall_started_at 持久化保留；runner 传 ledger_path。
  RED：test_partial_mutation_on_error_leaves_ledger_clean、test_wall_clock_survives_process_restart。
- **R01 Important**：run_existing/cancel 读 manifest 状态（伪造可绕过）。修复：canonical_state。
- **R12 Important**：comparison 缺 env 默认、/bin/true 硬编码。修复：ARENA_V1_BASELINE 默认 +
  agent_command 可注入。
- R13/R16/R17/R18 的 Minor 同步处理（preview stub 保留为设计、R13 测试补第二会话 403 待轮 2）。
