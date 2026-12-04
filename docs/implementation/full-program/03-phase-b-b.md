# 03 Phase B-b / V2.0b 深度质量与交付

## 目标与依赖

依赖 B-a 已验证的锚点、只读 Judge、DeliveryVersion。实现 DOCX/L3–L4、争议聚类、Deep、裁判团、人工复核、完整证据中心及最终交付、Office/PDF 导出和 Build Winner 审批 Apply。可选 Docling/OCR、严格 Tier2 和实验性代码 Fusion 不强制核心发布，只有通过各自实际测试才标支持。不得提前做 Task Pack 全套或 Track。

| ID | 任务（建议路径） | 验收 |
|---|---|---|
| BB01 | evidence/{docx,claims,groups,support,sufficiency}；多对多命题、反证/覆盖 | BB-T01–03 |
| BB02 | review/{baseline,challenge,panel,arbitration,budget}；冻结基线、Deep预算与裁判 | BB-T04–08 |
| BB03 | web 评审三栏/证据页/交付页、Decision/DeliveryVersion 重生成 | BB-T09/10 |
| BB04 | delivery/export；Word/Excel/PDF 渲染 PoC 与一致性 | BB-T11 |
| BB05 | delivery/build_apply；Winner plan/preview/approve/apply/verify | BB-T12/13 |
| BB06 | 可选隔离/实验融合独立 PoC、真实 Deep 两模式回归 | BB-T14/15 |

## 技术与数据契约

DOCX 段落/表格映射原件，复杂修订/低置信标限制；可选 Docling 扩展进程，安装、资源、权重及许可证授权，不阻断轻量核心。L3 支持性 supported/contradicted/partial/unresolved；L4 充分性 sufficient/insufficient/disputed；保留反证/资料缺失，推断不冒充事实。ClaimGroup={group_id,claim_ids,anchor_overlap,subject,period,amount/unit,mappings:[{claim_id,relation,reason,confidence,review_status}]}，先确定性预分桶后有限语义归并；拆分/汇总多对多，歧义不强合并，不跨 trial 用自由 claim_id 统计。

Deep：首轮独立→确定性校验→共享 Baseline（候选进入裁判前冻结）→Top-K 争议→2 个挑战者单轮质疑→复验→最多1次集中修正→裁判/仲裁→盲态合成。默认 Top-K=5、逻辑调用计划11/上限12、wall-clock1800秒、并发4（拟定可配置值，PoC 校准、运行前冻结）。计量 logical_stage_calls/api_requests/cli_invocations/turns/token 分开；API 工具续轮及重试计入相应上限，CLI 内部未知不能承诺硬控；权威预算预留/结算不依赖遥测。优先预留必要裁决/交付预算；触顶停新增，未决显式保留。未知请求不自动重发，追加授权才续作。Judge Panel Rule 程序、Evidence/Domain/Red Team/Chief 按预算选择；独立上下文、顺序 seed、共享基线、rubric 冻结和 veto；不简单平均或多数票。身份泄露记 compromised，原裁决不覆盖。

接口：Dispute={group_ids,positions,materiality,challenges,resolution,unresolved_reason}；JudgeReview={role,rubric_hash,baseline_hash,candidate_hash,order_seed,scores,veto,evidence_refs,rationale}；Decision 追加版本；冻结 verdict 绑定全部证据 hash。POST /runs/{id}/decisions、/verify、/deliver、/exports、/apply 等继承 A 认证/幂等/expected_version；Apply 按 plan→preview→approve→apply→verify，approval 绑定 repo、target HEAD、计划 hash、结果 hash。dirty/HEAD 变化拒绝，不自动 stash/reset/push/merge。默认 Winner；代码 Fusion 可选，用户选 hunk 或单 Agent 重写，独立集成 worktree 复验，失败保留 Winner。没有用户批准不可作用于主工作区。

Office 导出：MD/JSON 为统一源，Word/Excel/PDF 一致性，公式注入与路径安全；PoC Typst vs 结构化 HTML+浏览器打印，中文/长表/分页/字体/Mac与Windows安装实测，选定后锁定依赖；不强制重型组件。导出新文件、覆盖需确认。Tier2 仅隔离负例实测通过后标 held_out_verified；否则 Tier1 可信任务，风险阻断。容器不自动安装、不虚称断网云模型。

## 验收

| ID | Given/When/Then |
|---|---|
| BB-T01 | DOCX 章节/表格正确及错 locator→准确/明确失败 |
| BB-T02 | 引文存在但不支持结论、缺反证/覆盖→L3/L4 拒绝或未决；不能仅因票数通过 |
| BB-T03 | A 拆3条、B汇总1条、重叠/不同期/金额→多对多正确、歧义保留不误合 |
| BB-T04 | 多数错误、少数独有正确→按证据保留少数，错误否决 |
| BB-T05 | 多裁判读取→共享单基线、不同顺序和匿名、无重复全量基线；锚点/权重非法拒绝 |
| BB-T06 | 超 Top-K、限流、预算触顶→不超已冻结可控预算、不无限重试、未处理争议可见 |
| BB-T07 | 首轮冻结后修订/仲裁→新版本、原 hash 不变；无新增证据停止 |
| BB-T08 | 裁判/候选/scorecard篡改、提前揭盲→拒绝；未决不得宣称最终高确定性 |
| BB-T09 | 三栏预览原件/锚点、待核实/反证→位置可追溯，不虚构坐标；操作员改判留理由 |
| BB-T10 | 已交付后要求复验→新 DeliveryVersion、旧审批失效、Run不回退，默认盲态合成 |
| BB-T11 | 同源 MD/JSON/Word/Excel/PDF 导出→结论、金额、限定语一致、中文可读/分页，拒绝覆盖/公式注入 |
| BB-T12 | Build 计划后目标 dirty/HEAD改变/未批准→拒绝，无修改；合法批准只应用精确计划 |
| BB-T13 | 集成验证失败/冲突→不合并，保留 Winner/独立工作区与恢复证据 |
| BB-T14 | 可选 Tier2/代码 Fusion→单独负例、平台与授权证据；未启用标 not_supported，不声称通过 |
| BB-T15 | 真实 Document/Build 各至少一场 Deep，预算/证据/独立验收、A/B-a 回归，无 P0/P1 |

按 docs/validation/phase-b-b/ 记录 PoC、导出实测、审阅及门禁；Gate B-b 通过后进入 C。
