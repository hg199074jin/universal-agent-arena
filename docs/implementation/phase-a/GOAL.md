# 可直接发送给 ZCode 的 Goal 指令

启动 Goal 模式。任务：Universal Agent Arena Phase A / V1.5 稳定性与三页 Web 工作台，在一次 Goal 会话中尽可能完整完成预审、PoC、正式开发、独立评审和 Gate A 验收。

仓库：https://github.com/hg199074jin/universal-agent-arena

先同步 origin/main 并验证 HEAD；设计冻结基准 aae0176969b91b9778ddb328f7f714abd4064587（后续仅增加本交接包，不代表代码已升级）。完整读取 docs/implementation/phase-a/README.md 及该目录 01–10、GOAL.md，按索引读取冻结 V1.1 正文、一审 R01–R12、二审 R13–R16、现有源码与测试。创建或续用独立分支 feat/v1.5-phase-a 与独立 worktree，保留用户未提交变更。

执行 09 的 A01.1–A06.4 与 P01–P04：
1. 复跑基线、核查 B01–B09，细化模块/PR/依赖与 T00–T32 验收追踪。独立 Architect/Security/QA 审阅，逐条裁定并关闭 P0/P1（G0）。
2. 最小 PoC：权威事件+catalog、伴生锁、注册与恢复、业务/遥测分轨、索引重建、三状态机、认证会话；真实故障注入与四模拟 Worker 压测，独立核验 G1。未过不进入相依正式开发。
3. G0/G1 通过后自动继续 A02–A05：统一候选资格/配置/预检/模型记录/进程、事件日志与投影、单路 cancel/replay、最小 API/SSE、安全握手、任务页/匿名评审页/极简历史。先 RED/GREEN、小步提交、独立复核，不在每个普通任务停下来问用户。
4. A06 全量自测、安全/兼容/恢复、Mac/Windows 合成 Document+Build 真实 CLI 和 Web 验收、独立 reviewer 核对证据。按 T00–T32 逐项记录 PASS/FAIL/BLOCKED/NOT_APPLICABLE；只有所有必选通过、P0/P1=0 才称 Gate A PASS。
5. 将进度、计划、基线、缺陷裁定、PoC、验收矩阵、测试证据索引、回滚与遗留风险写入 docs/validation/phase-a/；每个小任务提交、更新 progress.md，可恢复。最终提交独立开发分支；本指令允许将脱敏代码/文档推送至该独立分支（不要提交真实 runs/config/secret），若远程权限受阻保留本地 commit 并报告；禁止 merge main、部署、force push。不要创建额外远程 PR 除非用户授权。

工程约束：不重做 Runner，不改 Magpie，不写死模型 ID，不擅自装全局软件/新订阅、修改全局 CLI、扩大权限或传输真实企业资料。保持 CLI-only 兼容、Tier1 诚实边界、三页范围。A 不实现 Review/Deep、HTTP API Adapter（模型 API，不是 A 的本地 Web API）、锚点/多格式解析、Fusion/Apply、完整七页、Track/黄金集、订阅收费。只实现 DeliveryVersion 状态骨架。不要为省 Token 削减必要核验；不修改 oracle 或降低门禁换取绿灯。

自主执行：普通可逆工程决策依规范继续，不必逐次请示；仅遇额外授权、核心 ADR 不可行、P0 安全/数据风险或关键环境缺失升级。可独立工作继续；无法取得另一平台/真实 CLI/独立评审时如实 BLOCKED，不假造 PASS，也不自动重试未知付费请求。一般阻塞约30分钟或两次证据化修复后登记升级。不要因为 PoC 完成就停止；只有 Gate A 通过，或无法安全继续且其余可完成任务已完成，才结束本 Goal。

本轮只做 Phase A；最终报告实际分支/commit、逐项通过与未通过、真实平台、证据索引、已知限制与回滚方案，等待用户决定是否合并和启动 B-a。
