# 01 全周期自主执行与可恢复管理

## 目标与分支

在单次用户授权的 Goal 中尽可能完成 A→B-a→B-b→C→D→F；不因阶段完成而停止。创建或续用独立 worktree 与 feat/v1.5-phase-a（已有开发时沿用、不重复开发）或新 feat/arena-v3-program（无已有工作时）。选定唯一集成分支，保留用户未提交修改；不强推、不自动合并 main、不部署。用户允许脱敏开发分支提交/推送；额外安装/全局变更、真实资料、购买额度、创建远程 PR 仍须明确授权。日历截止未指定；小任务建议 0.5–2 人日，不承诺工期。

## 门禁与连续推进

每阶段先读取阶段文档/前一阶段证据→细化文件级计划与测试契约→独立预审→RED/GREEN→小提交→独立复核→阶段验收。正常通过自动开始下一阶段。独立 reviewer 使用真实可用独立 Agent/新上下文，记录实际能力及审阅依据，不伪造多模型。每阶段记录 commit SHA、测试及证据、遗留事项、支持平台。核心依赖门禁不过，不在其上搭建虚假成功；可推进不依赖的任务。

- P0：越权、泄漏、数据损坏、盲审失效、重复付费/执行、验收作弊、错误合并或关键错误结论等，立即停止相关路径并修复、独立复验。
- P1：当前阶段必选功能、契约、跨阶段依赖、回归、关键验收失败，当前阶段修复；不能全部拖到最终。与具体平台相关且不影响已验证平台的真实环境缺失，记录 BLOCKED，不改原 Gate 定义；可继续对 Mac 上已验证的独立链路开发后续阶段，不能宣布 Gate A 等完整通过或跨平台发布。
- P2：非阻断外观、易用性、非关键性能、文档改进；可进入最终集中优化 backlog，需有优先级/复现/影响及回归计划，不能把 P0/P1 改称 P2。
- 外部限制：无 Windows、CLI/独立 reviewer 不可用、供应商限流、安装授权等单列 BLOCKED/UNVERIFIED；继续可安全独立推进的工作，不自动重发未知请求、不绕过权限。最终 Gate F 不得因延期而虚报 PASS。
- 默认 Tier 1 可信本机防误读；严格 Tier 2 与代码 Fusion 是冻结规范中的可选/实验能力，只有实际验证才标支持；高风险无严格隔离时阻断，不因本总 Goal 强制装容器。

## 持久项目记忆

新建开发分支 docs/validation/program/（公开内容仅脱敏），并保留各阶段 docs/validation/phase-a/ 等目录。每个任务结束、每次长会话恢复前、每次阶段门禁后更新：

- progress.md：总目标、冻结规范/交接包 commit、当前分支/HEAD、阶段/任务 ID、状态、下一步及依赖。
- task-ledger.json：task_id、stage、status TODO/IN_PROGRESS/PASS/FAIL/BLOCKED/DEFERRED、attempt、commit、test_ids、evidence_refs、blocker、next_action。
- gate-matrix.md：Gate A/B-a/B-b/C/D/F、Mac/Windows、必选/可选、实际结果、reviewer。
- decisions.md：ADR、偏离/原因、授权依据；不原地修改已冻结真值。
- backlog.md：P0/P1/P2、问题、复现、影响、owner、状态/修复 commit；P2 最终集中处理。
- evidence-index.md：命令、环境、fixture/hash、exit code、结果、证据位置；真实 runs/原始日志留本机，不提交秘密。
- 各阶段 baseline/preflight/poc/acceptance/review/release 报告按阶段保留。

示例任务记录（示例不是实际进度）：
```json
{"task_id":"BA02.1","stage":"B-a","status":"TODO","attempt":0,"commit":null,"test_ids":["BA-T02"],"evidence_refs":[],"blocker":null,"next_action":"implement after A dependency passes"}
```

每个小任务先登记 IN_PROGRESS，实施、测试及审阅完成后登记实际状态并提交；状态与代码 HEAD 一致。发生中断先读取总 Goal、progress/ledger/gate/backlog、git log/status、实际本机进程及上次测试，核对证据后续作。不能仅根据 IN_PROGRESS 就重发模型请求或重复创建 Run；恢复遵循 ADR-001 intent/result。长时间运行不等于无限重试，按预算/权限约束执行；限流默认不自动重试，已知可重试且获授权才限次退避。

## 工程与环境共用约定

继承 Phase A 04–08 的环境、代码规范、测试和沟通。每阶段维护实际安装/构建/测试命令、锁文件/许可证、接口及 schema 版本。旧 CLI/Skill 与已有 V1 run 保持兼容；新协议按版本读取，索引可重建。所有阶段共享唯一 Core、事件源和安全投影，不建第二 Runner，不改 Magpie、不硬编码模型 ID。新增依赖先 PoC，不擅自安装全局软件；缺授权则登记。每阶段预审细化 0.5–2 人日子任务、实际源码路径、RED/GREEN 和验收矩阵，不必等用户再发一套文档。

## 最终停止条件

Gate F 通过才宣布完整 V3.0 通过。若必选平台/授权缺失但所有能安全完成的工作已完成，交付 PARTIAL/BLOCKED + 精确补验收指令。不得把未来计划、mock、历史报告或自评当真实结果。用户最终决定合并/发布。
