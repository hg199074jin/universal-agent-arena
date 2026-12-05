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

## R1 / R01（2026-12-04）

- 权威派生：`canonical_state()` 重写 —— events.jsonl 存在时以事件流为事实（RUN_CREATED→CREATED、
  RUN_STATE_CHANGED.to 胜出）；无事件流的旧 run 回退 manifest 兼容视图（不补造事件）；损坏链
  fail-closed（CorruptStream）。
- 首轮实现引入回归（已修复）：refresh 读取路径曾用派生态**降级** manifest 终态，而 runner 子进程
  经 `update_public_status(state=...)` 直接写终态（AWAITING_JUDGE 等）不发事件 → wait_run 永不见
  终态（全量套件 hang 于 tests/e2e/test_phase_d_acceptance.py:50）。根因确认后按 R01 契约修法：
  **生产写路径事件化**（新增 `_set_run_state` 单一写入口，AWAITING_JUDGE/AWAITING_INTEGRATION/
  FAILED/cancel/lease-stale 全部走事件路径；状态机拒绝的兼容边落 manifest 但记
  STATE_WRITE_UNVALIDATED），**读取路径只标记不降级**（MANIFEST_STATE_MISMATCH 每对分歧仅记一次，
  status_run 暴露 authoritative_state）。
- RED：tests/unit/runtime/test_phase_r_r01.py（5 项，含 flap 回归与伪造终态断言）。
- 受影响生产调用链：runner.py 全部 run-state 写点收敛；status_run 增加 authoritative_state 字段。
- 全量回归：进行中（结果见 task-ledger.json 与 red-evidence.md）。

## Phase R follow-up（2026-12-05）

旧 `5b570b7` 自报 CODE PASS 被外部复审重新打开后，按
`docs/implementation/phase-r-followup/` 完成 V0–V11；最终套件 1002 tests（1 个
Windows skip）、S26/S27/浏览器证据和独立终审见
`docs/validation/phase-r-followup/final-report.md`。独立 reviewer 在最终代码
`5708fa4` 记 PASS（0 P0/P1）；真实模型/Windows/人工仍 PARTIAL/BLOCKED_EXTERNAL。
历史阶段状态保留不改写。
