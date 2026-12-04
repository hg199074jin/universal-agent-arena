# Universal Agent Arena 全周期 Goal（V1.5—V3.0）

启动 Goal 模式。用户希望在长期运行的本地 Mac 上一次性连续开发完整产品，而不是每个版本重新发指令。执行目标：从 Phase A / V1.5 到 B-a / V2.0a、B-b / V2.0b、C / V2.5、D / V3.0，最后 F 全链路回归、集中修复与交付。正常阶段门禁通过后自主继续，直至总目标完成或确实不能安全继续。

仓库：https://github.com/hg199074jin/universal-agent-arena 。同步 origin/main，核对当前 HEAD；读取 docs/implementation/full-program/README.md、GOAL.md、01–06 全部文件，并完整阅读 Phase A 01–10、冻结设计 V1.1、一审/二审裁定。已存在的 Phase A 工作分支/进度先核验续作，不重做、不覆盖未提交修改。新建独立 worktree 与 feat/arena-v3-program（或续用 feat/v1.5-phase-a）；保持单一集成分支与小步提交。

本总 Goal 覆盖旧 Phase A 文档中「A 完成停止/等用户再放行」的执行边界，不覆盖架构/安全/验收标准。产品目标 M01–M10 全保留；每阶段只做其范围，按依赖顺序自动进入下一阶段。不要把五版本并行一次性乱改，也不要提前实现依赖未通过的模块。

执行：
1. A：完整执行 Phase A 交接包 23 项任务和 T00–T32，G0 独立预审/G1 PoC 通过才大规模实现；完成 Gate A。
2. B-a：按 02-phase-b-a.md，Review 1+1、HTTP API Adapter、逻辑锚点、L1–L2、受控只读 Judge、MD/JSON Winner/简单 Fusion、Build 独立验证；完成 Gate B-a。
3. B-b：按 03-phase-b-b.md，DOCX/L3–L4、Deep、裁判团、人工复核、证据与交付 UI、Office/PDF、审批 Apply；完成 Gate B-b。
4. C：按 04-phase-c.md，六策略、动态升级、专业 Task Pack、预算及 Agent 管理；完成 Gate C。
5. D：按 05-phase-d.md，黄金集、Track、重复 trials、画像/趋势/回归；完成 Gate D。
6. F：按 06-final-integration.md，集中处理非阻断 backlog、跨阶段回归、真实产品对照和完整独立验收，形成 Gate F 最终报告。

各阶段先细化文件级计划/接口 schema/RED-GREEN 验收矩阵（无需用户再另写）；独立 Agent 预审和代码/证据复核。阶段内 P0/P1 立即整改、复验，不留到最后；P2 可登记在最终集中优化。门禁通过自动继续，不因计划、PoC、单阶段结束而停止。若关键 ADR 不可行或权限/安全/数据风险，升级最小决策；不受影响任务继续。Mac 常开不意味着 Windows 真机可用；若缺 Windows，标各相应 gate BLOCKED，仅在 Mac 已验证底座且独立依赖可满足时继续后续开发，最终不得宣称完整跨平台验收 PASS。不要假造独立评审、测试或真实模型证据。

每个小任务更新 docs/validation/program/progress.md、task-ledger.json、gate-matrix.md、decisions.md、backlog.md、evidence-index.md，并更新各阶段验收文档。把总目标、基线 commit、当前 HEAD、任务状态、测试/证据、未决风险和下一步持久化。每次恢复先读这些文件与 Git 状态、检查实际活跃进程/外部 intent，不重复已完成工作或未知模型请求。允许将脱敏代码/文档 push 到独立分支，不 force push、不自动创建 PR/merge main/部署。真实 runs/config/secret/企业资料不提交。

不重做 Runner、不改 Magpie、不硬编码模型 ID、不擅自安装全局软件/采购订阅/修改全局配置/扩大权限/外传真实资料。保留 V1 兼容、Tier1/2 诚实边界、冻结证据、人工批准、预算及只读工具。可选 Tier2、Docling/OCR、实验性代码 Fusion 只有授权且实际验证才启用，未启用不虚称支持。不建设账户、收费、订阅、商业计费或云端设施。不能为省 Token 减少必要核验，不能改 oracle/降门禁换取通过。

最终交付完整 V3.0 代码、测试、七页工作台及自然语言入口、实际使用/安装/回滚指南、所有阶段报告、总验收矩阵及证据、实际支持平台/模型、遗留风险；只有 Gate F 全部必选通过才宣布完成，否则诚实 PARTIAL/BLOCKED 及精确补验收步骤。完成所有安全可做的工作后停止，等待用户决定合并与发布，不进入商业化或后续版本。
