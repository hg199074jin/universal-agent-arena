# Phase C 验收证据（V2.5，2026-12-04）

- C01 strategy 包（planner/dag/gate）：`4541f39`；C-T01–04 单元测试。
- C02 usage/budget/escalation：`b188364`；C-T05–07。
- C03 taskpacks + 六包：`3ed93a6`；C-T08–10。
- C04 Web/CLI/Skill：`459949c`；C-T11/12（CLI/Web 同 plan_hash 实测）。
- 全量套件 504→535 OK（round-5 整改 ec1ed4e）；R6 复审：R5 缺陷全 CLOSED、新 1 P1 回归（UI plan_hash 提交顺序）→ 第六轮整改 3 行 JS + 结构测试闭环。全量回归待终局记录。
- fixture 版本：六包 1.0.0（pack_hash 见各包计算）；核心 1.5.0。
- Gate C 首轮 FAIL（3 P0+6 P1）→ 整改：loader fullmatch/不可变、escalate 授权、内容哈希、runner 接线（quorum/ledger/六策略矩阵/波次执行/用量/集成门禁/CLI/Web 冻结计划校验 + pack 注入 + UI 控件）；round-4 整改（web 计划哈希回归、UI 重复 ID、runner 波次键/混合分组/用量结算、pack_ref 路径校验）后复审。
- BLOCKED：真实模型 Deep 双模式（D18/D30 授权内）、Windows（Phase F）。
