# Phase R 证据索引

| 项 | 证据位置 | 说明 |
|---|---|---|
| R0 基线 | progress.md#R0 | HEAD a13d195；631 OK/skipped2；compileall+diff-check |
| R04 RED | red-evidence.md#R04 | 1 failure + 2 errors → GREEN 3 OK |
| R04 代码 | scripts/arena/review/{deep,baseline}.py、runner.py | score_source 强制；DEEP_REVIEW_INCOMPLETE |
| R04 测试 | tests/unit/review/test_phase_r_r04.py | 无评估器 incomplete / 来源 provenance / 非顺序 |
