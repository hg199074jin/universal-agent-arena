# Phase R 联合审核复现台账

审核锚点：`5232758a19406cf03d2e00fe14523053d7b464b0`；交接包 `a13d195`。

| ID | 审核声称 | 本地复现（新 SHA） | 状态 |
|---|---|---|---|
| J01 | Deep 固定评分 `accuracy=10*len(judges)` | 确认（deep.py Stage 8）；已 fail-closed 修复（R04 RED→GREEN） | FIXED_PENDING_WIRING（真实 evaluator 待 R07） |
| J02–J18 | 见 01-joint-review.md | 逐项复现中（R1–R5 各 slice 前先冻结 RED） | PENDING_REPRO |
