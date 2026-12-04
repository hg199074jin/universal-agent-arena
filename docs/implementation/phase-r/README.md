# Phase R · V3.0 发布前实质性整改交接包

基准：feat/arena-v3-program @ 5232758a19406cf03d2e00fe14523053d7b464b0（领先 main 119 提交，审核时）。
本包用于用户将 ChatGPT + Grok 联合审核一次性转交本地 ZCode。不是 V4.0，也不重做 Runner。
交付结论建议：Gate F FAIL / REQUIRE_FIXES（内部缺陷未关闭）；正式发布暂不放行。
原代码级 PASS 历史记录保留，不将历史评审改写成未发生。本包新增设计裁定在用户发出 GOAL.md 指令后生效；未收到该指令前不得假定批准权限变更。

## 阅读顺序

1. [GOAL.md](GOAL.md) 唯一启动入口。
2. [01-joint-review.md](01-joint-review.md) 两份审核归并、证据位置及分歧。
3. [02-program-control.md](02-program-control.md) R0–R6 执行、门禁、续跑、问题台账。
4. [03-runtime-security.md](03-runtime-security.md) R01–R03 权威事件、并发和 Build Apply。
5. [04-review-engine.md](04-review-engine.md) R04–R09 真实 Review/Deep、基线、HTTP、挑战与预算。
6. [05-benchmark-metrics.md](05-benchmark-metrics.md) R10–R12 映射、指标与三臂评测。
7. [06-web-workbench.md](06-web-workbench.md) R13–R17 受控跨端授权、Pack、证据、交付、Agent。
8. [07-real-acceptance.md](07-real-acceptance.md) R18–R19 浏览器、Office、实机及模型。
9. [08-acceptance-matrix.md](08-acceptance-matrix.md) R-T01–R-T50 可执行验收与依赖。
10. [09-release-and-handoff.md](09-release-and-handoff.md) R20 文档、终审、发布。
11. [10-fixtures-and-contracts.md](10-fixtures-and-contracts.md) 合成资料、反例、接口和测试证据。
12. [task-ledger.template.json](task-ledger.template.json) 20 项初始台账模板（非实际进度）。

原权威依据：[V1.1](../../superpowers/specs/2026-12-03-universal-agent-arena-v2-v3-product-architecture.md)、[一审](../../reviews/2026-12-03-v2-v3-architecture-review-resolution.md)、[二审 R16](../../reviews/2026-12-03-phase-a-preflight-addendum.md)、[全周期交接包](../full-program/README.md)、[原最终报告](../../validation/program/final-report.md)及 [API 契约](../../validation/program/api-contract.md)。本包不是改写历史；经用户启动后仅补充 ADR-R01–03、整改要求及执行边界。其他已冻结设计、安全、验收要求继续有效。相同名称 R01–R20 在本包均指整改任务，原一二审 R01–R16 保留原义，引用时加前缀。

| 阶段 | 任务 | 门禁 |
|---|---|---|
| R0 | 基线、独立预审、RED 与范围冻结 | Gate R0 |
| R1 | R01–03 权威数据及安全底座 | Gate R1 |
| R2 | R04–09 真正智能评审 | Gate R2 |
| R3 | R10–12 指标和三臂评测 | Gate R3 |
| R4 | R13–17 七页功能补齐 | Gate R4 |
| R5 | R18–19 可复现实测 | Gate R5 |
| R6 | R20 全量回归和终审 | Gate R6 |

正常通过自动进入下一阶段；局部真实外部阻断不阻断无依赖任务。P0/P1 内部未完成不得伪装外部 BLOCKED；无法完成安全相关依赖时拒绝继续该路径。
本包只含文档与台账模板，不声称任何代码修复或测试已运行。
