# 08 统一验收矩阵（50 项）

每项按 Given/When/Then 补真实命令、fixture/hash、实际输出、exit code、commit、独立 reviewer；以下是最低测试标准，不是 PASS 记录。R-T01–50 为新编号，不替代原 T00–T32/BA/BB/C/D/F 及 R01–16 冻结测试。用业务断言证明原错误不能再发生。合成测试不等于真实模型验收。

| ID | 任务 | 输入/操作 | 必须观察到的结果 |
|---|---|---|---|
| R-T01 | R0 | 当前 HEAD 与审核 SHA、084fa83 对比 | 冻结真实基线与变化，未提交数据不丢 |
| R-T02 | R0 | 全量测试、独立预审 | Ran/skip/fail/error 准确，J01–18 逐项证据 |
| R-T03 | R01 | manifest 假完成/假揭盲，调用真实 status/freeze | 权威恢复或拒绝，不能提前揭盲/重复执行 |
| R-T04 | R01 | manifest 删除、artifact 缺失、注册目录缺失 | 仅可证实内容重建，否则 CORRUPT/BLOCKED |
| R-T05 | R01 | torn-tail、完整行篡改、版本未知 | 可证实尾部恢复留备份，其余 fail-closed |
| R-T06 | R01 | intent 无 result、真实重启/并发 append | 不重发/不释放未知预算，锁和事件链正确 |
| R-T07 | R01 | SQLite 重建/备份分叉/tombstone | 语义等价，拒绝覆盖新权威事实/复活 |
| R-T08 | R02 | mutation 缺失/错误/过期版本 | 422/409，实际无副作用 |
| R-T09 | R02 | 同 key 同请求/异请求/跨会话 | 合法重放原结果，冲突409，未授权不泄露 |
| R-T10 | R02 | 两个进程同版本写入 | 原子 CAS 至多一个冲突性写成功 |
| R-T11 | R02 | CLI/Web 并发、崩溃重放 | 无重复模型调用、交付版本或文件修改 |
| R-T12 | R03 | 冻结 Winner 有实际 diff，Web plan/preview | 真实文件/patch/HEAD/hash；无目标修改 |
| R-T13 | R03 | 已授权 Web approve/apply；CLI 未批准/过期/dirty/HEAD 漂移 | 后端拒绝、目标 hash 不变 |
| R-T14 | R03 | CLI 合法计划及中途失败 | 精确应用/独立验证；失败真实状态和恢复证据 |
| R-T15 | R04 | 默认4裁判、交换角色顺序 | 无固定顺序评分，实际证据/rubric 来源 |
| R-T16 | R04 | 无 adapter、非法/空评分 | incomplete/blocked，不记录虚假完成 |
| R-T17 | R05 | 同输入不同候选 | 实质基线独立于候选，可复用相同 hash |
| R-T18 | R05 | 候选身份/私有 oracle 注入 | baseline 请求不包含，限制明确 |
| R-T19 | R07 | 本地协议 server 捕获请求 | 实际协议/tool schema、意图先于请求 |
| R-T20 | R07 | 断线/429/401/超时/错误 JSON | 错误分类，不静默 fallback/重发 |
| R-T21 | R07 | body usage/model 缺失与实际提供 | observed 与 configured 区分，真实/估计/unknown |
| R-T22 | R07 | 工具任意路径、shell/write、跨 run | 只读授权范围、大小/轮次上限生效 |
| R-T23 | R07/R09 | 并发预留及未知请求恢复 | 无重复额度、保留未知意图 |
| R-T24 | R06 | 嵌套引用、错金额、真引用不支持 | 独立评审实际核验/反证，非空结果有来源 |
| R-T25 | R06 | 小配置预算、无独立裁判 | 真实冻结预算，必要复核缺失不完成，不排名 |
| R-T26 | R08 | 多数错误少数正确、不同期同金额 | 按证据裁定，不能投票覆盖 |
| R-T27 | R08 | Top-K 两独立挑战者 | 两个批量实际请求/内容，引用反证 |
| R-T28 | R08 | 新证据/撤回/无证据新命题 | 合法修订版本、复验/拒绝，旧 hash 保留 |
| R-T29 | R08 | 仲裁无证据、候选篡改、早揭盲 | 未决/拒绝，不直接 adjudicated 或复活拒绝项 |
| R-T30 | R09 | 小预算、续轮、并发、wall timeout | 实际调用不超可控限额，必要裁判额度及 incomplete |
| R-T31 | R10 | 一对多/多对一/跨 case 同名 | 持久映射复合 ID，去重准确，歧义 pending |
| R-T32 | R10 | AI 建议/人工确认/未授权/删除 | 真值独立、可追溯、未授权不计、墓碑过滤 |
| R-T33 | R10 | 实际合成 Run/Trial 到映射 | 待核对→合成 oracle 确认→指标可复算 |
| R-T34 | R11 | oracle A；confirmed A+B；全漏报/未核对 | TP交集，完整全漏 recall0，未核对 pending |
| R-T35 | R11 | 同点重复试验/不同赛道同周 | 跨 trial 保留，趋势真实分桶 |
| R-T36 | R11 | 30启动1有效、失败/缺席/unknown | 排名门控，正确分母，unknown 非0 |
| R-T37 | R11 | 权威真实 fixture→Web/CLI/export | 同聚合，profile/leaderboard/趋势真实来源 |
| R-T38 | R12 | V1 基准 SHA/worktree 可用或不可用 | 条件检测，不需改源码，无无条件 skip |
| R-T39 | R12 | 三臂同合成输入/oracle | 真实三路径最终业务结果，TP/FP/FN 可复算 |
| R-T40 | R12 | 试验失败、重复、真实成本 unknown | 失败保留，配对统计/限制，非 AWAITING_JUDGE 质量 PASS |
| R-T41 | R13 | CLI A/Web B/未授权 C/重登录 | 受控 grant，授权详情/列表一致，索引自动同步 |
| R-T42 | R13 | 重放/过期/跨实例/伪造落地/read-only 写 | 拒绝，权限与盲审不回归 |
| R-T43 | R14 | 合法 Pack preview→confirm→实际 start | hash绑定、immutable、任务实际引用 |
| R-T44 | R14 | 非法路径/文件/权限/重复版本/写中断 | 无逃逸/权限扩大/可用半成品，oracle 不泄漏 |
| R-T45 | R15 | 主张定位 MD/CSV/XLSX/PDF/DOCX，跨 Run 同 ID | 真实授权锚点/L1–4/反证/改判，新版本；unsupported 诚实 |
| R-T46 | R16 | Web preview/execute/export v2/v10/download、改判 | 真实内容、版本/审批有效、拒绝注入/无权下载 |
| R-T47 | R17 | 生效 Agent、模板建任务、历史真实指标 | 七页非空壳，真实配置、计划、指标溯源 |
| R-T48 | R18 | 七页真实 DOM、错误、SSE、中文/键盘/窄屏 | 实际操作/网络/文件断言，脚本可复现；缺环境实测BLOCKED |
| R-T49 | R19 | 真实 HTTP/Review/Deep/Build/Office/Windows | 每项独立实测或真实外部阻断，合成不冒充真实 |
| R-T50 | R20 | 最终冻结 SHA 全量回归/独立终审 | 所有内部 P0/P1 关闭，证据与文档一致，无自动 merge |

门禁：R0=T01–02；R1=T03–14；R2=T15–30；R3=T31–40；R4=T41–47；R5=T48–49；R6=T50。R1–R4 合成/协议与安全必选测试不能因外部条件跳过；R5 工程必须实现，实测可分项 BLOCKED。每个阶段同时跑受影响原规范回归。R6 只有全部必选代码/工程通过、独立终审无 P0/P1 才可 Gate R CODE PASS；原 Gate F 必选真实项全部通过才 FULL PASS。

## 2026-12-05 Phase R follow-up evidence overlay

本矩阵的 50 项要求不变，也不把“测试数”当 PASS 记录。V0–V11 的实际证据、
生产入口、业务产物、RED/GREEN、外部阻断和最终独立终审统一登记在
`docs/validation/phase-r-followup/`：

- `acceptance-evidence.md`：S01–S28 索引
- `proof-ledger.json`：F-R01–16、S01–28、V3–V11 切片
- `final-report.md` / `review.md`：最终 SHA、全量计数、独立 verdict
- `unresolved.md`：真实模型/Windows/人工等 BLOCKED_EXTERNAL

R-T01–50 的受影响回归由最终全量 suite 覆盖；本矩阵上表历史内容保留，不因
follow-up 回溯改写。旧 `5b570b7` 的 CODE PASS 自报已被外部复审重新打开。
