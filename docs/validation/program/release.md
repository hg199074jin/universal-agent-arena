# V3.0 发布说明（draft，待 F13 终审后定稿）

**状态：Gate F 终审进行中。代码面 F01–F12 完成（603 OK）；Windows/真实模型/人工核
对/渲染面如实 BLOCKED（见 final-report.md §3）。不自动 merge main。**

覆盖范围（相对 V1.5）：
- Runtime：追加式 hash 链事件日志、catalog 注册+墓碑、SQLite 派生索引（幂等重建）、
  遥测分轨、Run/Attempt/BlindState 状态机、稳定匿名槽、单槽取消/重跑、一次性交换码
  认证、三页→七页本地 Web 工作台、doctor 诊断与崩溃恢复。
- 六策略矩阵：direct/review/race/debate/team/hybrid；canonical plan 哈希 CLI/Web 同源；
  Task Pack DAG + pack_ref；预算/用量/升级治理；Agent 管理（脱敏视图）。
- Phase D：黄金集两步人工门禁（actor 通道推导、oracle_reviewed_hash 绑定、split 完整性
  TOCTOU 守卫、tombstone fail-closed）、Track 冻结（case_refs/rubric/acceptance/policy）、
  trial（成员校验/seed 偏离/失败保留）、cohort 去重指标（metric_definition_version 1.0）、
  de-identified 报告导出（别名脱敏、tombstone 零贡献）、备份/恢复（哈希校验+tombstone
  不复活）。
- 评测：direct vs V3 配对 e2e（V1 臂 BLOCKED 如实记录）。

未覆盖（需外部条件）：Windows 真机、真实模型费用、人工核对项、Mac 浏览器渲染面。

验收：603 tests OK（提交后复跑）；每阶段独立评审；Gate D 代码级 PASS、终局 PARTIAL
（仅外部阻断项）。凭证与私有数据永不入库；性能/费用未知保持 null。
