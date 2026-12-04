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
