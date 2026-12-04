# 01 任务说明与需求文档

## 背景

V1 以 Python 标准库、Git 和四 CLI Adapter 实现 Document/Build 赛马、匿名评审、冻结与揭盲。当前仍有资格判定、配置读取、预检自动改配置、模型记录、进程清理、稳定匿名槽、结果体积和真实跨平台验收风险；主要由 Skill/CLI 启动，缺乏可恢复、实时的本地评审工作台。目标是稳定底座，而不是新一套多 Agent 产品。

## 目标与范围

- A01：复现现有基线并逐项核查 B01–B09。
- A02：统一 eligibility、配置优先级、预检 opt-in、稳定槽、进程与日志约束；Run/DeliveryVersion/BlindState 状态机骨架。
- A03：权威事件日志、catalog 注册/墓碑、伴生锁、业务/遥测分轨、SQLite 派生投影、幂等、恢复、legacy 只读。
- A04：最小本地服务、匿名 API/SSE、一次性交换码、单路取消/重跑。
- A05：三个真正可用页面：任务创建与实时进度、匿名并排评审（文本及代码 Diff）、极简历史；已有 freeze/reveal 统一校验；现有 Skill/CLI 兼容。
- A06：完整自动化、真实 Mac/Windows Document/Build E2E、安装与回滚说明、独立审阅及 Gate A。

用户故事：
1. 通过 ZCode Skill 或 CLI 创建任务，能看到 run_id 并打开本地浏览器；没有 Web 仍可使用原 CLI。
2. 页面可以启动同类 V1 任务、选择 Quick/Standard（Quick 是双选手预设；Deep 仍明确未实现），观察匿名阶段和已耗时，取消整场或单路，失败后仅重跑该槽。
3. 评审人可并排比较冻结候选、已有评分与 Diff；冻结前不暴露身份，不能通过浏览器网络响应/日志/错误绕过。仍使用现有宿主 ZCode 裁判，不要求新增模型服务或自动 Judge。UI 可显示等待外部裁判、合法导入/查看已有裁决，不伪造分数。
4. 关闭页面或重启本地服务后恢复已提交状态，未知模型请求不重发；删除 SQLite 后重建新协议索引；旧 run 仅只读查看，缺失状态明确未知。
5. 通过本地授权进入工作台后能跨授权页面导航、查看其他授权 run、创建任务；不开放任意本机文件或命令。

### 不做

V2.0a Review/HTTP API Adapter/逻辑锚点/文档新解析；V2.0b Deep/多裁判/Office导出/Build Apply；V2.5 六策略/Task Pack 编辑/Agent 管理；V3 Track/黄金集/排行；四个额外页面、复杂统计、完整迁移、Docker 严格隔离、收费设施、自建网关。B07 多格式和 B08 严格隐藏验收在后续阶段；A 仅现有文本证据、基础资源/快照完整性，不能把未来能力当作当前阻断。

### 优先级与截止

P0：权限/盲审/数据完整性/重复调用/错误正式赢家/失控进程/注册及恢复。
P1：功能契约、CLI/Skill 兼容、三页 MVP、Mac/Windows 实测和必要文档。
P2：不影响核心闭环的性能、外观及易用性优化；登记并说明是否延后。
无用户指定日历截止日期；按 09 的 0.5–2 人日小任务粒度推进（仅规划估计，不代表承诺工期），以可验证 Gate A 而非时间为完成条件。优先保证质量，必要时登记阻断，不压缩测试。

### 必交付

- 开发分支 feat/v1.5-phase-a（若已存在，核查状态后续作，不覆盖他人工作）；独立 worktree。具体模块见 03。
- Phase A 细化计划/独立预审、PoC 源码与测试、实现/新增 schema/API、三页 UI、安装运行/回滚。
- 每个 A01–A06 的 commit、变更、测试命令、exit code、证据 hash、缺陷与裁定。
- docs/validation/phase-a/{baseline,preflight,poc,traceability,acceptance,unresolved,release}.md（可分文件）；记录实际平台与缺失，不提交真实 runs。
- Gate A 汇总：02 每条 PASS/FAIL/BLOCKED/NOT_APPLICABLE（不适用须注明依据），所有必选均 PASS 才可称完成。未具备双平台环境时交付可移植代码及对应 BLOCKED 验收，禁止把 Gate A 宣称为通过。不得自行 merge main。

### 需求追踪

B01→A02/T01；B02/03→A02/T02/T03；B04→A02/T04；B05→A02/A04/T05/T06/T18；B06→A02/T07；B07→后续阶段；B08→A02/T08（严格 held-out 后续）；B09→A06/T30/T31。R13→A03/T15；R14→A03/T14；R15→A03/T09–T13；R16→A04/T22–T24；Review 人类可见性在 B-a，仅保留扩展字段，不开发。
