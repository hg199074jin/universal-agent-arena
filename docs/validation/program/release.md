# V3.0 发布说明（Gate F 终局 PARTIAL）

**状态：Gate F 终局 PARTIAL（round-3 代码面 PASS：0 P0 / 0 P1；三轮整改收敛；F05 性能检查已实测；M07 画像/排行榜/趋势、P2 批次、origin/main 五项真机缺陷修复已合入 3a5e045）。631 OK（skipped=2）。Windows/真实模型/人工核对/V1 臂/浏览器 DOM smoke 如实 BLOCKED（见 final-report.md §3）；Tier 2 严格隔离未实现。不自动 merge main。**

覆盖范围（相对 V1.5）：
- Runtime：hash 链事件日志、catalog+墓碑、SQLite 派生索引（幂等重建）、遥测分轨、状态机、稳定匿名槽、单槽取消/重跑、一次性交换码认证、七页本地 Web 工作台、doctor 诊断与崩溃恢复。
- 六策略矩阵：direct/review/race/debate/team/hybrid；plan 哈希 CLI/Web 同源；Task Pack DAG；预算/用量/升级治理；Agent 管理（脱敏视图）。
- Phase D：黄金集两步人工门禁（actor 通道推导、oracle 哈希绑定、split TOCTOU 守卫、tombstone fail-closed）、Track 冻结、trial、cohort 去重指标（metric_definition_version 1.0）、de-identified 导出（别名脱敏、tombstone 零贡献）、备份/恢复（哈希校验+tombstone 不复活）。
- 评测：direct vs V3 配对（墙钟秒+usage cost_status 真实聚合；V1 臂 skipTest BLOCKED）。

未覆盖（需外部条件）：Windows 真机、真实模型费用、人工核对项、Mac 浏览器 DOM 渲染面、Tier 2 隔离。验收：631 OK（提交后复跑，skipped=2；含 F05 性能基线、M07/P2 回归与 main 同步回归）；每阶段独立评审；Gate D 代码级 PASS、终局 PARTIAL（仅外部阻断）。凭证与私有数据永不入库；费用未知保持 unknown。
