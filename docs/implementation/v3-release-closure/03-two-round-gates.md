# 03 两轮执行、完整源码复审及最终门禁

## 0. 全仓覆盖不是全仓已通过
audit-inventory.json 是审计基线文件清单，含路径/blob SHA/大小/本次筛查程度。Round1 创建 docs/validation/v3-release-closure/{file-review.jsonl,ledger.json,round1.md,round2.md,release-checklist.md}（可附脱敏日志/机器可读产物）。对所有 runtime/前端源文件（90）、测试代码（123非空）、26 schemas、配置、Skill、Task Pack（66）逐项本地核对，新增/变化文件也入台账；文档/图片等非运行文件核查其契约/证据用途，不机械要求代码评审。每条记录 path/blob_sha/category/reviewer/entrypoints/risks/tests/decision/evidence_ref，不得仅填“已读”。逐文件核查运行路径、错误处理、权限、输入/输出数据、并发/恢复、测试可证伪性。独立 reviewer 按模块分工，可并行，但必须一位 integration reviewer 检查跨模块契约与最终实际产品，不能让实现者独立自证；模型/角色身份、是否有 shell/实际测试都真实记录。主 agent 做可复核的本地执行，另一审阅者实际跑关键负例或独立读取其原始输出。不同家族无法证明时记录，不伪造。
本次 ChatGPT 静态结论不是 release approval。Round1 本地在基线先运行既有完整 suite、compile、七页浏览器、检查 git status、确定原1002是否复现；V1 pinned full SHA 可取得，依赖项目局部安装；查旧测试无无条件跳过、无删断言/降级。新 RED 在旧代码确实失败，非适用测试说明原因；若发现审计判断错误，用原 SHA 的真实反证关闭，不强行改代码。旧报告只追加索引/新版本。
 
## 1. Round 1：完整修复及审计（一个正式轮次）
- 起点：安全同步本包 HEAD，保护工作树；固定 baseline 和环境清单，创建闭环台账（复制 template 到 validation）。先完成 A(RC01/02)及 C(RC04 的 hard refuse/hash/path)，必要时临时硬禁不安全执行（仅开发分支，不宣称已完成）。
- 并行在依赖已满足后完成 B(RC03), D(RC05), E(RC06), G(RC08/09 的计划), H(RC10/11)；F(RC07)与E/G/交付真实竖切；C 完成真实 add/modify/delete；最终统一跑 G01–G12 的自动化部分和 Mac 真机预演。共享 authority 文件同一 owner，避免多 Agent 冲突。每组一个或若干小提交、逐项 RED/GREEN、完整生产链证明。
- 同时做完整文件审计（0节），不限制审阅者只找 RC01–11。发现新 P0/P1 必须记录并在第一轮可修则修；P2仅涉及实际首发可用性/可靠性者处理，其余入 backlog。停止新增功能、依赖和大重构。
- Round1 结束冻结唯一 RC1 代码 SHA、报告、测试记录、具体残余 issue 清单。独立 reviewer 必须从原始需求+本包门禁检查全部，不接受“测试数上涨/修改点关闭”代替。原50+28矩阵逐条保留证据引用及未完成原因，不复写历史 PASS。

## 2. Round 2：只收尾，不新增阶段
- 基于 RC1 的独立残余清单定向修复（以及任何验证中发现的真正阻断）；不重新设计已完成模块，不追求无穷 P2 优化，不扩大范围。对受影响模块补 RED、复验全部依赖门禁；一旦最终 SHA 冻结，重跑 G01–12 + 原有全量 suite + 浏览器 + Mac 真实有限模型链 + clean install/upgrade/rollback。
- 最终 reviewer 对 RC1→RC2 diff 全量复审并复核关键不变量、端到端产物；所有 runtime 文件的 coverage ledger 要么同 SHA 已审、要么增量重审（不能以文件统计替代）。独立签核 0 未关闭 P0/P1、实际输出通过、真实环境标注准确。只报告 docs 变动可不重跑运行测试，必须验证 diff 仅文档/证据。运行文件一改，最终 SHA 必须重验相应门禁且全量回归绑定新 SHA。
- 两轮是发布审核节点，不限制必要的小修/测试次数；不能自动开第三轮。第二轮仍有 P0/P1、必验环境失败或证据不全 → NO_GO，保留 RC candidate、失败最小复现及明确恢复建议，其他独立成果可留。不得以用户希望上线为由放行不安全版本。不得将本地真实模型不可用称为软件已真实通过；可发布测试版，不能标 stable。
 
## 3. 最终12项门禁（同最终 SHA）
| ID | 必须实际通过的条件 | 标准证据/反证 |
|---|---|---|
| G01 | 一次性外部调用+预算 | pending intent=0重发；双进程一次发送；损坏恢复保留11；deadline；4 worker role/API实际事件一一对应 |
| G02 | 状态、快照、决策、交付原子性 | 并发旧 seq/版本、篡改内部hash、崩溃、torn tail、旧版/重放拒绝；真实恢复 |
| G03 | Build 安全应用 | 修改已批准 plan/路径逃逸/未授权→0目标变动；真实 add/modify/delete，preimage、CLI-only、独立验收 |
| G04 | 所有 API/CLI scope、盲审/Oracle | 全路由 authz matrix；无授权/过期/空 scoped、跨 run、未揭盲、数据隔离；合法路径仍可用 |
| G05 | 实际资料→可追溯证据 | XLSX/PDF/DOCX/CSV/MD/Build 原件链；解析前限额/超限/扫描件诚实；Excel真实 sheet/cell，PDF真实页或明确 document-level |
| G06 | L3/L4 及真实报告 | 原文真实但结论错误拒绝；5000/165可复算；撤回不复活、少数正确；实际 Office/PDF 解析 |
| G07 | 通用基线 | 不依赖财务输入；正常无问题、制度/合同/代码/Build 都能完成有内容基线；输入不足才BLOCKED |
| G08 | 六策略+Deep+Skill | 全生产计划；4 worker Debate完整在11+1预算内；必要角色失败不能freeze；Team/Hybrid/Quick实测；Skill自然触发同入口 |
| G09 | 真实评价语义 | 完整复合键、无/空oracle、未知/未完成、0发现；原始/最终分离；原生三臂及可复算数字；不虚称真实模型质量 |
| G10 | 备份、恢复、重建、安装回滚 | mappings/evaluations等恢复完整、hash一致、损坏/分叉/中断拒绝；clean install→upgrade→rollback，旧版只读 |
| G11 | 首发产品真实操作 | Mac已授权真实模型：Document Standard/四Agent Deep、Build（独立测试+实际安全 apply）、自然语言 Skill，七页实际浏览器、Word/Excel/PDF；无真实资料/secret泄漏 |
| G12 | 最终 release gate | 全仓文件覆盖台账、原50+28+本12门禁、全量单元/集成/e2e、compile、独立 reviewer 0 P0/P1、版本/README/安装/限制及可回滚发布 |

G11 必须证明真实模型软件闭环而不是证明准确率；测试用脱敏合成资料。真实人工黄金集/真实三臂商业价值、Windows V3、MS Office 专有应用渲染在缺实际条件时分别注明未评测/未认证，不能称 Gate F FULL PASS；Mac stable 可先发（但 Mac 的 G11 不可豁免）。Tier2、云、计费非必验。默认 synthetic CI 无真实模型调用，发布本地真机 probe 不上传数据。
 
## 4. 证据记录最小格式
每个 RC/G gate: baseline_sha / final_code_sha / exact_command / input_fixture_sha256 / red_observation / green_observation / exit_code / authoritative_event_or_artifact_refs / independent_consumer_read / actual_business_output / negative_assertion / reviewer / status / residual。真实模型仅保存 run_id、实际授权来源类别、role/数量、observed 能力状态、hash、真实用量/费用 unknown（脱敏）、成功/失败，不写 endpoint credential、私有环境或企业资料。浏览器保存实际截图/DOM操作/下载解析；截图存在不等于验收。每条台账从 TODO→RUNNING→PASS/FAIL/BLOCKED_EXTERNAL，必要外部项单独，不预填 PASS。不允许使用“以后可补验”关闭内部问题。 
