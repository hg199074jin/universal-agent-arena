# Phase R 进度

## R0（2026-12-04）

- 基线冻结：HEAD `a13d195`（审核基准 5232758 + 交接文档）；工作树干净。
- 基线命令：`PYTHONPATH=scripts python3 -m unittest discover -s tests -t .` → Ran 631 / OK / skipped=2；
  `python3 -m compileall -q scripts tests` OK；`git diff --check` OK。
- 首个最小提交（fail-closed）：R04 固定评分生产路径关闭 ——
  `judge_review` 强制 `score_source`（scores 与来源必须同现，否则 ValueError）；
  `run_deep_review(judge_evaluator=...)` 仅从真实/显式测试评估器取分，无评估器时 INCOMPLETE；
  runner 仅在 `completed` 时发 DEEP_REVIEW_COMPLETED，否则 DEEP_REVIEW_INCOMPLETE（冻结门禁按既有
  `review.deep.completed` 自动阻断）。
- RED 证据：`tests/unit/review/test_phase_r_r04.py` 在修复前 1 failure + 2 errors（见 red-evidence.md）。
- 受影响既有测试按诚实口径更新：2 处 test-only evaluator（显式测试替身）、2 处端到端断言改为
  INCOMPLETE（不伪造完成）、1 处补 score_source。
