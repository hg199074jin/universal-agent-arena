# Phase R follow-up · 有限范围的产品闭环整改

外部复审基准：b70b215eab66e50140424a7c3b83b774cfface12；代码评审基准 5b570b7。两者之间只改最终报告、RED 证据和台账。本包是上一轮 Phase R 的补充交接，不重新设计 V4、不重开已验证功能、不扩张产品范围。用户发出 GOAL 后按本文档执行。

外部复审结论：**Gate R CODE PASS 暂不认可，REQUIRE_FIXES**。此前固定评分 P0 已实质关闭，新增真实 Deep evaluator、挑战/修正记录、只读授权、权威状态读取、条件式 V1 探测均应保留。仍有内部缺口；不是仅差真实模型 Probe。

## 一次性阅读顺序

**技术负责人自审补充（优先阅读）**：[09 自审及消歧](09-owner-self-review.md)、[10 Core 事务/评审契约](10-core-contracts.md)、[11 数据/Web 契约](11-data-web-contracts.md)、[12 竖切片及标准输出](12-vertical-slices-and-golden-output.md)。这些是已有任务的明确实施口径，不新增范围。先读 GOAL 与09–12，再按相关01–08逐切片实施。
1. [GOAL.md](GOAL.md)：唯一执行入口。
2. [01-review-disposition.md](01-review-disposition.md)：F-R01–16 证据、关闭条件、已认可修复。
3. [02-execution-and-gates.md](02-execution-and-gates.md)：五工作包依赖、最小修复切片、验收和终止纪律。
4. [03-wp1-review.md](03-wp1-review.md)：Standard Review、真实基线、HTTP、Deep 版本及仲裁。
5. [04-wp2-security.md](04-wp2-security.md)：原子预算、CAS、授权、真实 Build Plan。
6. [05-wp3-benchmark.md](05-wp3-benchmark.md)：每试验评分、生产/Track、画像、三臂闭环。
7. [06-wp4-workbench.md](06-wp4-workbench.md)：Pack、证据、Document 交付、Agent/历史。
8. [07-wp5-acceptance.md](07-wp5-acceptance.md)：可复现浏览器、合成审计案例、真实环境、最终报告。
9. [08-acceptance-proof.md](08-acceptance-proof.md)：28 项追加验收及 50 项原矩阵回钩。
10. [proof-ledger.template.json](proof-ledger.template.json)：16 个发现的待核验机器可读台账。

权威依据：[原 Phase R](../phase-r/README.md)、[原 50 项矩阵](../phase-r/08-acceptance-matrix.md)、[原合成夹具](../phase-r/10-fixtures-and-contracts.md)、[完整程序交接](../full-program/README.md)、[原 V1.1 架构](../../superpowers/specs/2026-12-03-universal-agent-arena-v2-v3-product-architecture.md)、[开发方最终报告](../../validation/phase-r/final-report.md)、[开发方未决](../../validation/phase-r/unresolved.md)。本包保留 ADR-R01–03（授权 CLI Run、受控 Web Pack、Web Document 写操作与 Build CLI-only）。不降低原 gate 或擅改架构、预算、安全边界。F-R 编号是复审发现，不与原 R01–20 或原一二审 R01–16 混同。

## 五工作包（固定范围）
| WP | 必须产出 | 主要发现 |
|---|---|---|
| WP1 | 标准及 Deep 实际评审闭环，真实候选/证据/评分契约 | F-R01–05 |
| WP2 | 安全请求及写入事务，真实 Build 计划 | F-R14–16、预算 F-R05a |
| WP3 | 实际三臂质量与隔离统计/画像 | F-R06–09 |
| WP4 | 用户可操作的真实七页工作台 | F-R10–12、R17 |
| WP5 | 可复现产品操作脚本、Office/真实环境、最终证据审查 | F-R13、原 R19–20 |

预算发现的原复审正文第四节未单列编号，本包用 F-R05a，纳入 F-R05 家族但独立证据。16 项发现编号保持 F-R01–16，台账 F-R05 同时包含评分/仲裁与预算子项，实际验收分别绑定 WP1、WP2。此调整是编号整理，不遗漏预算。

本包现含15份文件（原11份+4份自审补充）；仅为文档/台账模板。没有运行测试、改运行代码、关闭任务或保证下一轮通过。若局部风险尚未复现，先查实际链路；若已有新提交解决，直接以真实证据复验，不机械重做。
