# Universal Agent Arena V2.0—V3.0 产品架构设计规范与分阶段实施方案

- 文档版本：1.0
- 日期：2026-12-03（项目文档采用北京时间日期）
- 状态：产品方向已获用户确认；本规范为拟实施的技术基线，具体技术选型与阈值须经独立审阅及验证
- 基准：main @ c21fa6d8aebb46ae879a934607cb14a7e0b292e4
- 范围：V1.5 稳定与工作台基础 → V2.0 质量保障 → V2.5 智能工作流 → V3.0 评测实验室
- 原始设计：[V1 设计规范](2026-12-01-universal-agent-arena-design.md)、[V1 实施计划](../plans/2026-12-01-universal-agent-arena.md)
- 原始验收：[核心验收报告](../../validation/core-acceptance.md)、[本机预检](../../validation/local-preflight.md)
- 约束：本规范不代表新功能已实现，不以设计文档替代测试，不包含账户、收费、订阅、计费、云端商业基础设施。

## 1. 产品愿景与范围

Universal Agent Arena 是本地优先、模型无关的 AI 任务质量保障与决策系统。用户交付任务和资料，Arena 调度一个或多个独立 Agent，进行确定性校验、证据核验、交叉质疑、多裁判裁决及择优融合，最终交付可用、可核验、可追溯的成果。

产品价值不等于 Agent 数量，也不等于排行榜冠军。关键是相对单 Agent 减少重大错误、降低误报与返工、增加独有有效发现、缩短人工复核时间。保留 BYOK/BYOS，复用用户已经拥有的 CLI、模型订阅和 Magpie 路由；实际接入必须符合供应商条款，不保证所有订阅均允许自动化使用。

第一批场景：
- Document：企业资料审计、合同审查、财务数据核查、报告复核、一般研究。
- Build：同需求独立实现、代码评审、架构论证、缺陷修复。
- 两类场景共享运行、证据、裁判、成果和评测协议；领域逻辑位于 Task Pack，不污染通用核心。

非目标：重做 Magpie、Orca、IDE、通用聊天客户端；默认云端传输企业数据；自动部署或未经批准合并代码；无限多轮讨论；开发收费设施。Linux 和 Orca 专属适配器保持后续独立项目，未经实机验收不得宣称支持。

## 2. 已确认需求与模块边界

| ID | 模块 | 优先级 | 主交付版本 |
|---|---|---|---|
| M01 | 智能赛马策略引擎 | P0 | V2.5 |
| M02 | 多轮赛马与交叉质疑 | P0 | V2.0 |
| M03 | 通用结构化证据核验引擎 | P0 | V2.0 |
| M04 | 多裁判与独立仲裁 | P0 | V2.0 |
| M05 | 最优成果融合与一键交付 | P0 | V2.0 |
| M06 | 专业任务模板与工作流库 | P1 | V2.5 |
| M07 | Agent 能力画像与长期战绩 | P1 | V3.0 |
| M08 | 本地 Web 裁决工作台 | P0 | V1.5 基础，逐版本扩展 |
| M09 | 实时观测、运行控制与用量管理 | P0 | V1.5 基础，V2.5 完善 |
| M10 | 黄金用例集与回归评测 | P1 | V3.0 |

P0 表示核心价值或阻断依赖，不表示一次开发完成。V1.5 必须先完成可靠性和共享协议；V2.0 是质量引擎，而非单纯增加 UI；V2.5 将执行策略和领域配置开放给用户；V3.0 实现持续评测和反馈积累。

Gemini/Grok 建议裁定：采纳并排评审、主动只读查证、多裁判及顺序随机化、Rubric 校验、人类改判、黄金集、单路重跑、轨迹回放、SQLite、隐藏验收、重复试验和趋势；有条件采纳一键 Merge/PR（确认+独立验收）、实时日志（盲审前脱敏）、成本硬熔断（有可靠计量及执行能力时）、断点续跑（仅已验证 CLI 能力）；暂缓独立 TUI、详细系统资源监控、复杂可视化工作流编辑器。保留全部原方案前七项。

## 3. V1 基线及必须修复的问题

截至基准提交，已有四 CLI Adapter、Document/Build 工作区隔离、Schema、匿名评审、结果冻结与揭盲、Skill、模型预检和 Windows 适配。历史报告记录 Mac 两场四 CLI 真实验收以及 84 项测试，最新提交说明为 119 项通过；Windows Document E2E 由 README 记录。未在本规范编写时复跑，私有 runs/ 原始证据未提交，因此这些属于历史报告，不是本轮独立验收。

V1.5 前置整改清单：

| ID | 风险/核查点 | 必须达到的结果 |
|---|---|---|
| B01 | runner.py 与 results.py 的 eligible 判定重复，NOT_VERIFIED 或清理失败可能被后续覆盖 | 单一资格函数；Build 无验收不得标 PASSED 或正式胜者；进程失败/清理失败不能被合法 JSON 洗白 |
| B02 | 未传 --config 时使用默认配置，Skill 在不同系统的加载行为不同 | 显式配置 > 环境指定 > repo 本地配置 > 安全默认；记录来源，CLI/Web/Skill 一致 |
| B03 | model_expectations 自动修改 CLI 持久化设置；可能与并发任务及日常使用冲突 | 默认检查并报告，优先单场显式参数；持久修复需用户明确授权或既有 opt-in，锁、备份、原子写、回读验证；禁止写 Magpie |
| B04 | 运行时模型证据不足、模型多样性不一定真实 | requested/configured/observed 三层分别记录，未知不伪造；网关回执仅在可关联时采用 |
| B05 | 进程树清理、SIGKILL 遗留、Windows 清理、状态恢复与日志无上限 | PID+启动身份、心跳租约、恢复扫描、残留告警；有界日志与截断标记；不得声称同账号进程已强制隔离 |
| B06 | Quick 轮换不持久化、匿名槽可能变化 | 冻结稳定 public slot 与独立私有 identity mapping；持久轮换；裁判顺序另行随机 |
| B07 | 文本证据核验不足以支撑 PDF/Excel/Word 专业业务 | V2.0 结构化定位、计算、支持性与充分性判定 |
| B08 | Schema 缺乏体积/路径限制，测试及 Diff 完整性启发式 | 文件、JSON、路径、日志、解压、资源限制；隐藏验收；快照及基准完整性检查 |
| B09 | Windows Build、当前版本真实多 CLI 未独立复验 | Mac/Windows 两模式单独 E2E；按实测矩阵标记可用、受限或阻断 |

以上是源码重点阅读和历史报告导出的待验证缺陷/风险，开发时先以 RED 复现，再修复，不把未经验证的猜测当作已证实故障。

## 4. 总体架构与兼容性

```mermaid
flowchart TD
  A[Skill / CLI] --> S[Arena Service API]
  B[本地 Web 工作台] --> S
  A --> C[Arena Core]
  S --> C
  C --> W[任务策略与状态机]
  W --> R[现有 Runner / Scheduler / Adapters]
  R --> D[独立工作区与候选快照]
  D --> E[证据与确定性验收]
  E --> Q[Deep 质疑 / Judge Panel / 仲裁]
  Q --> F[融合与交付门禁]
  F --> H[人工复核与成果导出]
  W --> L[事件与 SQLite 索引]
  Q --> L
  F --> L
  H --> T[反馈 / 黄金集 / Track]
  T --> L
```

架构原则：
1. 保留 Python Runner 与 CLI start/status/wait/cancel/verify/freeze/reveal；无 Web 时仍可工作。服务和 Skill 使用同一 Core API，不各自实现调度。
2. 运行档案的冻结文件及 hash 是证据来源；SQLite 是状态协调、检索和分析索引。索引必须可重建；不可用时禁止假装运行已完成。新运行使用事务、事件序号和 outbox/恢复机制连接两者，不双写无校验。
3. UI 不直接读 runs/ 私有文件，不向浏览器开放任意本机路径或 Shell。Web 后端按运行、阶段、角色投影数据。
4. 推荐 FastAPI、React+TypeScript、shadcn/ui、SQLite WAL、SSE、Monaco Diff Editor、PDF.js、ECharts；Docling 及专用解析器为可选能力。V1 CLI-only 仍尽量保持轻依赖；Web 静态打包，最终用户不应必须安装 Node 工具链。依赖选型、版本、安装体积、许可证和安全更新经 PoC 后冻结，不能只因本文件推荐就强制引入。
5. 默认本机 127.0.0.1 随机/明确端口，不对公网开放；前端和 API 同源，禁止默认遥测。文件与 DB 放用户私有数据目录，可配置；不存入 Git。
6. Adapter 按 capability 声明版本、模型/effort、日志事件、resume、取消、用量、权限档位及输入支持；未知能力显式降级，不猜参数。Host 逐步抽象为 ZCode/其他 Skill 或明确配置的 Judge Adapter，不绑死模型。

建议新增目录（实现时按现有包迁移，禁止同时存在两个 Runner）：
- scripts/arena/runtime/：state、events、attempts、recovery、usage
- scripts/arena/evidence/：ingest、locators、checks、claims、policies
- scripts/arena/review/：challenge、panel、rubric、arbitration
- scripts/arena/delivery/：synthesis、export、build_apply
- scripts/arena/strategy/：planner、gate、taskpacks
- scripts/arena/benchmark/：golden、track、metrics、regression
- scripts/arena/storage/：SQLite、migrations、artifact_index
- scripts/arena/web/：本地 API、安全与事件投影
- web/：UI、组件、构建与端到端测试
- task-packs/、schemas/、tests/fixtures/、tests/security/、tests/e2e/

目录只是建议，不要求无收益地搬迁旧代码。新增协议采用 schema_version，保留 worker-result 1.0 解析和旧 run 导入；V2 通过兼容映射，不修改历史冻结内容。DB migration 有版本、备份、前进迁移、失败回滚和重建测试。

## 5. 数据模型、状态机与公共协议

### 5.1 实体

| 实体 | 最小关键字段/关系 |
|---|---|
| TaskSpec | task_id、version、text、input_snapshot_id、acceptance_spec_id、pack_version、risk、scope、hash |
| Run | run_id、task_hash、race_type、workspace_type、strategy、review_depth、state、policy_hash、created_at、parent_run_id |
| WorkerSlot | run_id、slot_id、private_agent_ref、config_hash；同一 run 公共 slot 稳定 |
| Attempt | attempt_id、slot_id、attempt_no、retry_of、baseline_hash、status、pid_identity、start/end、eligible_reason、snapshot_id |
| Artifact | artifact_id、run_id、attempt_id、kind、relative_path、sha256、size、visibility、created_at |
| AgentProfile | cli/version、requested_model、configured_model、observed_model、effort、provider、config_fingerprint、capabilities、provenance |
| EvidenceRef | ref_id、artifact_id、source_hash、locator_type、locator_payload、excerpt/value、extractor_version |
| Claim | claim_id、statement、kind、subject、period、amount/unit（可空）、evidence_ids、counter_evidence_ids、limitations、status |
| CheckResult | check_id、claim_id、layer、rule_version、inputs_hash、expected/actual、status、reason |
| Dispute | dispute_id、claim_ids、positions、materiality、challenge_round、resolution、unresolved_reason |
| JudgeReview | judge_id、panel_role、order_seed、rubric_hash、candidate_hash、scores、veto、evidence_refs、rationale |
| Decision | decision_id、version、claim_id、decision_type、actor_type、reason、previous_id、source_hashes、timestamp |
| Delivery | delivery_id、strategy、decision_version、artifact_ids、validation_status、approval_ref |
| UsageRecord | attempt_id、metric、value/null、unit、source、observed/estimated/unknown、pricing_version、coverage |
| Event | run_id、seq、event_id、occurred_at、kind、public_slot、attempt_id、payload、visibility |
| GoldenCase / Track | case_version、input_hash、oracle_version、label_provenance、split、track_version、frozen_rules、trial_ids |

所有金额计算使用 Decimal 或等价精确定点方法，保留币种、原始单位及舍入规则；不能把不同单位直接合计。原始文件不可变，不用 UI 标注覆盖它。每个报告结论可回查 decision→claim→check→evidence→artifact。私有 identity、原始日志、路径映射不出现在盲审公共投影。数据库启用外键、唯一键 (run_id,seq)、(slot_id,attempt_no)、索引和事务；仅写入必要元数据，超大文件保留在私有 artifacts。

### 5.2 Run 与 Attempt 状态

Run 主线：
CREATED → PREFLIGHT → INPUT_FROZEN → QUEUED → RUNNING → CANDIDATES_FROZEN → VERIFYING → CHALLENGING（可选）→ JUDGING → VERDICT_FROZEN → REVEALED → SYNTHESIZING → DELIVERY_VALIDATING → AWAITING_APPROVAL（需要时）→ DELIVERED。

失败/中断类：BLOCKED、FAILED、CANCELLED、INTERRUPTED；部分候选失败由 quorum 与 degradation 字段表达，不能把部分成功直接写成全部成功。原 V1 AWAITING_JUDGE 映射至冻结候选、等待评审的兼容阶段；旧状态保留原值及映射表。任意状态转换必须校验允许边及前置条件，持久化事件，终态不原地重开。

Attempt：PENDING→STARTING→RUNNING→SUCCEEDED/FAILED/BLOCKED/TIMEOUT/CANCELLED/INTERRUPTED→冻结（独立属性）；有效资格是派生值，由进程成功、清理、Schema、快照和适用的验收门禁统一决定。Build 未配置独立验收时可提供未验证候选，但不得计入正式 verified ranking/winner 或执行 apply。零有效：FAILED_NO_VALID_CANDIDATE；一有效：DEGRADED_SINGLE_CANDIDATE，仅核验；二以上可排名；少于请求数量标 PARTIAL_QUORUM。

### 5.3 事件、恢复、单路重跑（M09）

事件类型：RUN_CREATED、PREFLIGHT_RESULT、INPUT_FROZEN、WORKER_QUEUED、WORKER_STARTED、TOOL_CALLED、FILE_CHANGED、WORKER_HEARTBEAT、USAGE_UPDATED、WORKER_FINISHED、WORKER_TIMEOUT、ATTEMPT_CANCELLED、REPLAY_REQUESTED、RESULT_FROZEN、CHECK_COMPLETED、DISPUTE_OPENED、JUDGE_COMPLETED、VERDICT_FROZEN、REVEALED、DELIVERY_VALIDATED、EXPORT_COMPLETED、HUMAN_DECISION。

SSE 使用单调 seq 和 Last-Event-ID 断线补传，客户端去重；事件保留策略、分页、日志截断需显式可见。只展示实际事件，无法推断百分比时显示阶段、已耗时、状态和超时倒计时，不伪造 73% 进度。工具调用/文件变更只能从已授权 CLI 事件或快照差异获得。

单路控制：
- 取消只作用于指定 attempt 的进程树，核验 PID 启动标识；清理不确定标 INTERRUPTED/cleanup_uncertain。
- Replay 创建新 attempt 和独立工作区，保留旧日志/快照；按同一 task/input/acceptance/config hash 重跑。改变模型或替换选手时记录新配置、非等条件重跑，不删除旧尝试。
- 第一轮冻结及裁决后不得偷偷替换候选；如需重跑，创建子 run 或新评审版本，重新冻结/裁决；不能污染既有排名。
- Resume 仅在 CLI 明确支持、工作区及会话可验证时开放，默认是全新 attempt，不把 replay 冒充 token 级断点。
- 宿主重启恢复队列、事件及已冻结成果；对状态未知的进程不自动重发付费请求。幂等键、租约、锁及孤儿清理分别测试。
- 限流自动重试默认关闭；用户启用时仅对明确可重试的未完成阶段，次数、退避、最大额度有限，保留原失败；认证/权限/完整性失败不自动绕过。

用量：每次任务预估区间须标来源，缺数据则 unknown。时间、并发可由 Runner 强制；轮次、token、费用仅在 CLI 支持可靠计量与控制时执行，不能用估计宣称硬上限。总费用区分 API 实际金额、按定价估算、订阅额度、未知。价格版本和币种记录；订阅不能虚构单次真实账单。用户设置预算，触顶停止新调度并按已验证能力取消活跃任务；不可强制的维度显示警告。盲审前不显示身份关联用量与原始日志，揭盲后才能看完整比较。

## 6. M08 本地 Web 裁决工作台

定位：Review-first 而非 terminal-first。Orca 可继续用于人工查看终端和 Worktree，Arena 负责质量、对比、证据和最终交付。Skill 启动任务后返回 run_id 与工作台链接；Web 创建任务走相同 API；现有 CLI 不依赖服务常驻。

### 6.1 页面与交互

| 页面 | V1.5 基础能力 | 后续扩展 |
|---|---|---|
| 任务中心 | 创建任务、输入目录选择、状态队列、匿名实时进度、取消、单路重跑 | 自动策略、预算、审批与批量筛选 |
| 评审中心（重点） | 匿名候选卡、评分和结论并排、文本/Diff | 争议矩阵、证据高亮、多裁判、人工标注 |
| 证据中心 | 证据索引、文本定位、原件哈希 | PDF 页/区域、Word 段落、Excel 单元格、计算复核 |
| 最终交付 | 已有报告/JSON 的安全导出 | Winner/Fusion/Human Select、Word/Excel/PDF、Build apply |
| Agent 管理 | CLI 探测、模型期望/实际、配置来源 | 能力矩阵、连通性、策略选择 |
| 历史战绩 | 旧 run 导入、可过滤列表、单次比较 | 任务类型画像、趋势、费用/耗时 Pareto |
| 任务模板 | 内置简报、查看 Rubric | Task Pack 编辑、版本、Track/黄金集 |

评审页桌面端三栏：左侧任务简报、验收规则、候选切换与评分维度；中间候选结论矩阵/文档对比/Monaco Diff；右侧原始证据预览、检查结果和人工操作。支持二候选精读及多候选横向矩阵；窄屏折叠，不强迫四列长文本。状态应有文本，不仅依靠颜色；键盘导航、可读对比度、中文表格、空/错/加载/部分结果状态必须测试。

人工确认、驳回、要求复验均要求理由或结构化原因；写入新 Decision 版本，不能覆盖 AI 原裁决、删除反证、改变已冻结评分。变更后旧交付标 stale，重新生成和验收。真实“揭盲”是不可逆审计事件，不能像演示原型切换开关一样假装恢复盲审；用户主动提前查看身份时，记录 blind_compromised，另建全新 Judge 上下文或标为非盲审。

### 6.2 API 初始契约（拟议，不是现有命令）

- POST /api/v1/runs：task_spec、input_handle、strategy、config_ref、idempotency_key → run_id
- GET /api/v1/runs、GET /api/v1/runs/{id}：分页、过滤、公共状态
- GET /api/v1/runs/{id}/events：SSE；支持断线续读
- POST /api/v1/runs/{id}/cancel；POST /api/v1/runs/{id}/slots/{slot}/cancel 或 replay
- GET /api/v1/runs/{id}/candidates、/disputes、/reviews、/decisions：阶段校验的匿名投影
- POST /api/v1/runs/{id}/verify：claim_id / ref_id，不接受任意路径
- GET /api/v1/artifacts/{id}/preview：授权、版本、类型、大小控制、脱敏
- POST /api/v1/runs/{id}/decisions：base_version + reason，冲突返回 409
- POST /api/v1/runs/{id}/freeze、/reveal：前置条件校验、hash 验证；提前揭盲返回明确拒绝
- POST /api/v1/runs/{id}/deliver、/exports、/apply：计划/预览/授权/执行分开，版本绑定
- GET /api/v1/agents、/history、/packs、/tracks；后续加入基准评测接口。

统一 error_code/message/retryable/request_id；对并发写入使用 expected_version 和幂等键；409 状态冲突、403 越权、422 输入无效。具体 JSON Schema/OpenAPI 在 V1.5 先冻结最小版本。命令拟新增 arena web、arena doctor、arena replay、arena export、arena benchmark（先保留现有 python scripts/arena.py 的使用方式）。浏览器目录选择通过显式授权本地路径或受控选择器，不默认扫描 HOME。

### 6.3 本地安全

Loopback 不等于安全：随机本地会话令牌、Host/Origin 校验、同源、CSRF 防护、拒绝 DNS rebinding 和跨源调用；令牌不写 URL 查询或日志。目录白名单、realpath/Windows reparse point 校验、防路径穿越、文件类型/大小限制、原件只读、禁止任意命令。Markdown/HTML/文件预览均视为不可信，禁脚本及任意外链加载，CSP、安全 iframe；PDF/文档解析受进程和资源隔离。公网绑定、远程访问不在当前范围。无收费账户不等于无本地访问保护。

## 7. M03 通用证据核验引擎

核心原则：找到原文 ≠ 支持结论。程序负责可确定性验证，AI 负责需要语义/专业判断的部分，人工负责最终重大决策。结论按事实、推断、风险区分，不用置信度分数替代证据。

| 层 | 核验内容 | 输出 |
|---|---|---|
| L1 存在性 | 文件、哈希、定位、来源真实可定位 | matched/missing/stale/unsupported |
| L2 准确性 | 数值、主体、期间、单位、计算、引用位置 | pass/fail/unresolved |
| L3 支持性 | 证据能否支持具体命题及限定条件 | supported/contradicted/partial/unresolved |
| L4 充分性 | 反证、资料缺失、适用范围、完整性 | sufficient/insufficient/disputed |

输入先生成稳定快照、文件清单、hash、提取器版本；解析结果是派生资料，保留到原件的精确映射。仅接受已授权输入清单中的 artifact_id；源变化视为 stale，不能拿新版覆盖历史核验。缺少 locator 或不支持格式，标未核验，不以全文存在替代精确核查。OCR 记录识别置信、页区域，低置信/关键金额需人工确认。网页/法规需原文版本、来源、访问时间、适用期间，未验证现行效力不得确定性定性。

| 格式 | locator 设计 | 主要检查 |
|---|---|---|
| TXT/Markdown | 行号范围、章节、字符区间 | 引用、范围 |
| CSV | 稳定行 ID、列名、行 hash | 过滤、分组、合计、重复项 |
| XLSX | sheet、A1 range、raw/cached/formula | 单元格、金额、勾稽；公式缓存与重算区分 |
| PDF | 页码(1-based)、bounding box、text span | 原文、表格、版面；扫描件 OCR |
| DOCX | 段落 ID、章节、表号/行列 | 条款、表格、修订/抽取限制 |
| 图片 | 像素 bbox、OCR token、源 hash | 视觉证据、低置信人工复核 |
| Git | commit、relative_path、line range、diff hunk | 基准、变更、代码证据 |
| Test | fixture hash、argv_id、stdout/exit code、环境 | 独立验收，不能信 worker 自报 |
| Web/法规 | source URL、snapshot hash、有效期、条款 | 原文与适用性，版本留存 |

Docling 用于 PDF/Office 结构化解析可行性验证，Excel 优先直接读取单元格及公式；不要将第三方解析器当作结论支持性裁判。对复杂 PDF、合并单元格、公式、缺页、扫描件做负向测试；不支持格式标 unavailable。初始 V2.0 强制覆盖 TXT/MD、CSV、XLSX、文本 PDF、DOCX、Git/Test；扫描件 OCR、网页/法规在能力确证后启用，失败显式降级。专业法规库不作为本次通用核心承诺。

数值规则应可复算：输入值/来源、算法版本、币种、舍入、过滤范围、重复处理全部归档。例如两笔相同金额并不充分证明重复支付：还须核实合同/付款义务、冲销退款、交易主体。无销账记录不能直接推断未出账或收入流失。对否定性结论，必须验证样本及数据覆盖范围。

关键结论最终标 supported_fact、supported_risk、unresolved、rejected/disputed，不支持则收窄或拒绝。确定性失败不能由多数票覆盖；人工可另行提交有理由、有新增证据的变更版本。

## 8. M02 Deep 多轮交叉质疑

第一轮独立执行、同一 TaskSpec/输入/验收、无其他候选信息。冻结全部有效候选后，以 Claim 聚类构建争议清单（同主体/事项/期间/金额/命题，不按措辞盲目去重）。对重大差异、独有发现、证据薄弱、潜在反证、红旗或抽样一致项启动质疑。

流程：独立作答 → 初步确定性校验 → 匿名定向质疑 → 原件复验 → 有限修正 → 裁判裁决。第二轮使用新上下文、独立只读副本，只给争议所需资料和匿名候选。挑战任务按预算分配，避免全员读所有完整报告；未争议但未证实的事项仍不得通过。每条挑战包含 target_claim_id、challenge_type、counter_evidence、reason、proposed_check、status。原始答案与评分不覆盖；修订为新版本并记录回应、依据和变更。

默认建议最多一轮挑战+一轮定向修正，可配置上限（不是性能结论）。停止条件：无新增重大证据、关键争议已裁定、达到轮次/时间/额度、无法核验而保留争议。禁止以一致意见作为收敛标准；重大争议未解决不得宣称高确定性。无法提供有效只读隔离时禁用高风险挑战或标受限。

## 9. M04 多裁判、主动核验与仲裁

Role：Rule Judge（程序，Schema/计算/测试）、Evidence Judge（只读查证）、Domain Judge（专业）、Red Team Judge（反证/漏报）、Chief Judge（仲裁）。普通任务可只启用必要角色，Deep/高风险配置不同模型家族、fresh context，避免同模型评自身；无独立模型可用时标 judge_independence_unverified。支持 ZCode 现有裁判入口，不强制增加模型订阅。

Rubric 版本化：维度 ID、权重、0–100 锚点、硬否决规则、适用任务、缺失项处理；冻结前检查权重合计 100、无重复/冲突、分数锚点单调、有限数值。Document 初始权重证据30/专业25/覆盖20/边界15/交付10；Build 初始验收30/功能25/维护20/风险15/文档10，继承 V1；可在 Task Pack 中设定并冻结。成本和耗时单独展示，默认不混入质量分。每个裁判独立随机候选顺序，记录 seed 与映射（不公开真实身份），进行顺序交换回归、同家族偏差观察。裁判须先建立基线再读候选。

裁判只读权限应由实际可验证的 OS/沙箱、挂载或受控工具实现，不靠 prompt。程序先执行确定性校验，AI 可通过白名单 verify API 及只读预览主动复核。候选输出、原件文本、工具日志视为数据，不能作为裁判指令。裁判输出 schema，逐项给证据与否决原因。缺少证据的评分不能绕开 gate。多裁判分歧按维度、命题和证据级别仲裁，不直接取平均或多数票；严重错误、伪造、数据越界、测试篡改硬否决。无法解决的分歧进入人工待办。

Verdict/scorecard 绑定任务、候选、rubric、check、dispute、blind-map hash，冻结后重新核验全部哈希方可 reveal。人工改判以追加事件和 decision version 留痕。首席裁判缺失时可保留各评审，不伪造最终结论。

## 10. M05 成果融合、交付及独立验收

支持 Winner（采用单候选）、Fusion（提取各候选有效贡献）、Human Select（逐项人工选择）。默认可推荐 Fusion，用户可覆盖。不是将文本简单拼接；Synthesis Agent 只获得已裁定 claim、证据及可复验的材料，不能将被拒事项恢复为事实。输出 claim→来源候选→decision→artifact 的追溯图；任何新命题重新进入核验。存在冲突、资料不足或未解争议，显式保留；最终交付必须报告未解决项、降级、适用范围与证据。

Document：Markdown/JSON 为基础交付；Word、Excel、PDF 通过受控导出器，保留问题清单、证据索引、金额及限定语。检查跨格式结论和数值一致、附件可打开、中文渲染及分页、空项、导出文件 hash。默认新文件，不覆盖源资料，指定目录和覆盖动作需确认；防公式注入、HTML 注入及路径穿越。

Build：保留四候选同基准 commit 的独立 worktree。Winner 或 Fusion 先应用到独立 integration worktree/branch，明确选中 Diff，处理冲突；不得拼接四个分支直接合并。冻结集成快照，独立运行可信 acceptance_argv、公开及 held-out 夹具，记录测试/配置变更、退出码、Diff、基准。验收夹具与秘密 oracle 不进入 Worker 工作区或可访问环境；只有真实隔离或等价限制验证后才能称 held-out，单纯目录隐藏不算。测试命令由可信用户/Task Pack 声明，不能由 Worker 自报或任意注入。缺少隐藏验收、无法确认隔离或测试不充分时标记验收边界。

Apply/PR 采用 plan→preview→approve→apply→verify 流程；确认前展示 repo、目标分支、目标 HEAD、变更文件、测试结果、冲突及潜在风险。批准绑定精确计划 hash、当前 HEAD、结果 hash；主目录 dirty 或基准变化则拒绝并重新计划，不自动 stash、覆盖、push、merge 或 deploy。用户明确确认后方可执行指定应用；创建 PR 也属于单独授权的远程操作。失败保留独立分支及回滚说明，不擅自重写历史。

## 11. M01 智能赛马策略引擎（V2.5）

三个旧维度仍正交：race_type Mission/Track，workspace_type Document/Build，review_depth Standard/Deep；新增 strategy，不以 Quick 替代评审深度。Quick 仍是两选手预设。

| Strategy | 流程 | 适用 |
|---|---|---|
| Direct | 单执行+必要确定性检查 | 简单低风险 |
| Review | 单执行+独立复核 | 常规报告/代码复核 |
| Race | 2–N 独立执行+比较 | 同题多方案 |
| Debate | Race+定向质疑+复验 | 高风险或分歧 |
| Team | 分工执行+接口验收 | 大任务拆分 |
| Hybrid | 分工子任务内赛马/复核+集成验收 | 复杂跨阶段任务 |

Direct 不宣称赛马排名；Team 的不同子任务结果不可直接横向排名；Hybrid 仅对同基准子任务比较。每种策略生成可读的 execution plan：子任务 DAG、参与角色、选择理由、依赖、风险、验收、最大调用次数、时长及可计量预算。用户可显式指定/覆盖。自动分类先规则+有限 AI 建议，风险与数据授权由策略门禁，不由模型自评独立决定。

动态升级：Review 在确定性失败、关键证据不足、重大矛盾、覆盖不足、无法验收或高风险时建议增加独立候选，必要时进入 Debate。已有授权预算内方可自动升级，越界须确认；不因多次尝试就降低验收标准。每次升级有 event、原因和新增成本，原冻结结果不变。历史画像在样本充分且模型身份可信时作为推荐因素，冷启动采用显式配置和轮换。能力不足则降级/阻断，不静默切换 provider。

## 12. M06 专业 Task Pack 与工作流库

```text
task-packs/<pack-id>/<version>/
  pack.yaml
  task-template.md
  worker-instructions.md
  judge-rubric.yaml
  evidence-rules.yaml
  assertions/
  golden-cases/
  output-templates/
```

manifest 包含 id、version、min_core_version、workspace_type、策略及角色需求、input/output_schema、rubric、evidence rules、assertions、permissions、acceptance refs、兼容性、许可证、hash。运行时冻结整包版本及 hash，历史任务不随包升级改变。配置先 schema 校验，提示词与数据隔离；导入外部 pack 默认不执行任意脚本、网络或 Shell，只有白名单声明、来源验证和用户许可后才能执行。私有 oracle 不随 worker instructions 发送。编辑产生新版本，可查看 Diff、回滚选择，不改历史运行。

首批任务包：企业资料问题识别、审计报告复核、合同风险审查、财务数据勾稽、代码需求实现、代码架构/安全评审。领域规则与通用验证协议分开；优先复用已有审计项目的公开接口/成果协议，不耦合其内部实现，不把企业数据提交到公开仓库。任何专业规则/法规更新均需验证适用性和版本。

## 13. M07/M10 能力画像、黄金集与评测实验室（V3.0）

Production Race 服务实际交付，可使用不同 CLI、模型、预算；Controlled Benchmark 服务科学比较，需要固定题目、输入、验收、评分、执行条件并记录变化变量。若 CLI 与模型都变化，只能解释为组合能力差异。记录 task type、CLI/version、模型请求/配置/观测、provider、effort、tool 权限、pack/rubric/oracle 版本、试验编号、硬件/环境标识（最小必要），不将未知实际模型归为确定模型。

人工反馈：确认/驳回/补充漏报/修订金额/重新分类/改写都记录独立事件，保留原裁决和理由。只有用户主动选择、授权、脱敏并审核 oracle 后才进入私有 GoldenCase；不得将 AI 自评、人工无理由点击或未决争议直接作为真值。版本化 labels、反例、input_snapshot、acceptance，分 dev/holdout；防止训练/优化与验收泄漏，按企业/项目/时间或相关任务族隔离，不随机拆分高度重复样本。

Track 包含 case refs、固定规则和配对 trials、随机顺序、运行预算。初期目标每类至少一小批经人工确认的典型与反例（建议审计、合同、代码、文档各 5–10，非现有规模）。先建立可复现质量门禁，再扩大题量，不为了漂亮排行榜先造 140 道未验证题。重复试验默认建议 3 次以上按预算调整；报告样本数、均值、方差、配对差异、置信区间（适用时），数据太少标 insufficient_sample，不宣称显著。固定隐藏评测集与阈值，变更 oracle 需新版本，禁止为通过而修改答案或剔除失败样本。

指标契约：
- precision = TP/(TP+FP)，recall = TP/(TP+FN)，需要经确认真值；生产任务无完整真值时显示不可计算，不假称覆盖率。
- 独有有效发现贡献：该选手独自提出且经验证的 claim 数 / 同场验证通过且去重后的全部 claim 数；同时给绝对数量，重复试验按稳定 claim ID。
- 证据支持率：已验证支持的主张数 / 被核验主张数；另报未核验占全部主张比例，防挑容易项。
- 独立验收通过率、任务成功/超时/阻断/取消率：按所有 eligible-for-attempt 任务分别统计，不只算成功场。
- 胜率：仅正式可排名的同类型同规则有效比赛；平局、部分 quorum、无排名单独统计；给参与次数和缺席率。
- 人工改判率、最终成果采纳率、人工复核耗时、严重误报、漏报及新增贡献；记录操作口径，不拿自动导出冒充真实采纳。
- 成本/耗时：观测、估算、未知分开；报告覆盖率、分位数、用量和 Pareto，不把未知费用当 0。

初期不做统一 ELO 跨领域大榜。按场景、配置、版本和期间分组，展示样本量、风险、贡献及趋势；推荐引擎需最低样本与独立评测证据，冷启动不宣称最优。用户数据默认本地，支持导出、备份、删除；删除私有数据后统计索引同步更新，历史冻结引用缺失明确标记。任何对外共享需明确授权与脱敏。

## 14. 安全、隐私、可靠性及发布约束

威胁模型：不可信输入/仓库、Worker 提示注入和恶意输出、候选自报、同用户读取私有目录、路径穿越、恶意文件解析、泄漏凭据、进程孤儿、网页跨源访问、隐藏测试泄漏、未经批准的代码合并。随机工作区、chmod 和 Git Worktree 不是 OS 隔离；V1 restricted-unattended 保留，不默认 YOLO。高风险任务需要外部可验证隔离或阻断；明确模型提供商可能接收业务资料，local-first 只表示本机编排和存储，不承诺推理不出本机。未经授权的企业资料禁止传给外部模型。

日志和输出设大小/文件数/时长/解压比限制；日志私有、脱敏、保留期限可配置；不能把 token、真实目录或用户隐私放公共 API。跨平台路径（Unicode、空格、长路径、symlink/junction、.cmd）专项测试。保留备份和恢复演练；Windows ACL 与 macOS 权限分别验证。执行产物只读预览，危险内容不执行。任何自动安装、修改用户全局设置、联网、push/merge/deploy 均需明确授权，不依赖 Worker 自律。

许可证：当前仓库 License TBD，本规范不代为选择。第三方项目只作为设计参考；复用代码、模型 API、组件及打包前，形成 SPDX/许可证清单与商业使用、分发、商标、供应商条款审查。未完成则不得声明可商用或分发。

## 15. 分阶段实施方案

采用小 PR、TDD RED→GREEN→REFACTOR、独立评审、真实验收。每阶段先读现有代码与历史测试，建立基线，新增协议优先做兼容性测试；不自动提交主分支或部署候选代码。每个 PR 包含目标、非目标、变更、测试、失败/未验证、回滚、配置迁移。使用 docs/validation/v*-acceptance.md 记录证据，原始 runs 私有，不提交真实企业资料或凭据。

### Phase A / V1.5：稳定性与可视化基础

- A01 基线：锁定 commit，复跑全部现有单测/fake-cli；复现 B01–B09 中适用问题，列 P0/P1/P2。
- A02 统一资格、状态机、模型配置来源、预检 opt-in、PID/cleanup 和日志约束；补 Quick 稳定槽。
- A03 Event、Attempt、Artifact 和 SQLite migrations；旧 run 幂等导入、事件重放、恢复对账。
- A04 单路 cancel/replay、SSE、API 投影与安全门禁；模拟限流/失败、重启、断线。
- A05 Web 基础：任务、评审、证据、交付、Agent、历史、模板页面最小功能；匿名候选与文本/Diff 对比，Skill/CLI 共用入口。
- A06 Mac/Windows 实机验收：Document/Build 分开；测试无 Web CLI、浏览器正常退出后任务继续、重新打开可恢复；不自动重复请求。
- Gate A：原有测试无退化；fake-cli 四选手全流程、0/1/2+ quorum、单路失败重跑、状态恢复、路径/跨源/盲审负例通过；旧 run 导入可重建；每个宣称支持平台的实机证据齐全。无 P0/P1 未关闭，缺平台/CLI 标受限。

### Phase B / V2.0：通用质量保障引擎

- B10 先冻结 Claim/EvidenceRef/Check/Decision/Rubric v2 Schema，兼容 worker-result 1.0。
- B11 文档解析 PoC：MD/CSV/XLSX/PDF/DOCX/Git/Test；记录原件坐标与 extractor version；提供不支持状态。
- B12 L1–L4 验证、金额/主体/期间/公式、反证、Active Judge 只读访问；不支持/低置信 fail-closed。
- B13 Deep 定向质疑、争议聚类、有限轮次/修正、独立基线；裁判团、顺序随机、冻结/揭盲和仲裁。
- B14 Winner/Fusion/Human Select，结构化交付、Word/Excel/PDF/Markdown/JSON，证据高亮及人工改判。
- B15 Build 隐藏验收、融合独立 integration worktree、apply plan/preview/approve、反篡改。
- Gate B：跨格式定位与数值反例、唯一正确发现、多数错误、假引用、资料缺失、诱导提示、裁判顺序、冻结篡改、提前揭盲、融合新错误、隐藏测试泄漏、未批准 apply 全部具备 RED/GREEN。真实 Document 与 Build 至少各一场 Deep E2E；人工逐条核验最终关键结论；不能自动通过已知不支持证据。无 P0/P1。

### Phase C / V2.5：策略与专业能力

- C01 六策略的 plan/执行协议，先 Direct/Review/Race/Debate 后 Team/Hybrid；用 DAG 和失败传播测试。
- C02 质量门禁动态升级，用户预算/时限、能力声明、可控费用和 usage provenance；替补选手非等条件标记。
- C03 Task Pack Schema、版本、导入安全、断言、输出模板；初始审计/合同/财务/代码包。
- C04 Web 任务模板、策略选择、预估/实际用量、失败恢复、交付配置；Agent Adapter 能力矩阵。
- Gate C：同一任务跨 Skill/CLI/Web 得到同一冻结 plan；六策略独立验收，不同子任务不混排；动态升级有原因、预算门禁和停止条件；恶意 pack 不执行；真实业务任务确认比固定四 Agent 更灵活，不以减少调用次数替代质量达标。无 P0/P1。

### Phase D / V3.0：评测实验室

- D01 人工反馈回流与私有黄金集，脱敏、版本化、dev/holdout 分割、oracle 独立管理。
- D02 Track、重复 trials、配对运行、冻结基准与回归门禁；固定 fixture、不可见 oracle。
- D03 指标字典、可追溯 SQL/计算、未知模型/费用、样本不足、缺席与失败统计。
- D04 画像、排行榜、趋势、质量/耗时/费用 Pareto；基于真实历史的场景推荐，冷启动与漂移告警。
- D05 回归报告与导出、隐私删除/备份、重新构建 DB。
- Gate D：用独立夹具验证指标公式、分母、缺失值、平局、独有贡献、重复试验和泄漏防护；同一 Track 配对评测单 Agent、V1 与 V3，报告差异和置信边界；不足样本如实标注。人工改判不得回写冻结历史。无 P0/P1。

建议任务依赖 A→B→C→D，V1.5 数据结构预留后续实体；UI 每阶段纵向交付真实功能，不建设大而全的空壳。每阶段可单独发布、回滚，下一阶段必须经过独立审阅裁定，不将未完成内容标为已完成。

## 16. 独立验收与产品有效性

测试分层：纯函数/Schema 单测 → fake CLI/模拟 API 集成 → 安全与故障注入 → 真实 CLI → Mac/Windows 本机 Web E2E → 独立专业人工验收。任何通过记录注明 commit、平台、CLI/model 证据、输入 hash、命令、exit code、结果 hash、未验证项、费用覆盖。CI 绿灯不能代替真实 CLI；无法在当前平台实测则显式标记，不造结果。

| Gate | 关键反例/断言 |
|---|---|
| G01 配置/模型 | 未传 config 的加载顺序；无效 effort；requested≠observed；修复授权/备份/锁；未验证模型不得记为真实 |
| G02 运行 | 0/1/2/4 有效候选、超时、取消、PID 重用、残留进程、恢复、重复请求、单路重跑不改其他候选 |
| G03 隔离/盲审 | symlink/junction/路径穿越、输出注入、身份泄漏、随机顺序、提前 reveal、候选/scorecard/hash 篡改 |
| G04 证据 | 错页/错格/错行/错主体/错期/错金额/同名文件/公式缓存/缺失/反证，均不得错误通过 |
| G05 质疑/裁判 | 多数一致错误、少数独有正确、虚构证据、重大 veto、无新增证据时停止、不可解决争议保留 |
| G06 交付 | 拒绝结论未复活、合成新命题重核验、Word/Excel/PDF/JSON 一致、主目录 dirty/HEAD 改变拒绝、融合后独立测试 |
| G07 Web | SSE 重连、无伪进度、路径白名单、Host/Origin/CSRF、XSS、中文预览、匿名/揭盲隔离、人工操作留痕 |
| G08 评测 | 指标分母、未知费用、模型身份、失败样本、oracle 泄漏、dev/holdout、配对 trials、低样本告警 |

产品验收须设置对照组：同一资料/任务上单 Agent、现 V1 Race、新版本（各策略），先冻结真值/验收规则；独立人工标注，不让开发者事后改 oracle。度量严重错误、precision/recall（真值可得时）、独有有效发现、证据支持与覆盖、人工修改量/复核时间、独立验收、运行成功率、耗时/费用。以实测基线确定目标和允许的质量/成本退化阈值，再冻结门禁；本规范不虚构准确率或节省比例。最低硬要求：测试集中已知重大伪证据、篡改验收、未经批准 apply 不得被放行；所有强制安全门禁通过。业务有效性若未优于对照组或出现重大退化，不能只靠新增功能宣布升级成功。

## 17. 开源参考与吸收边界

以下来自前期方案及 Gemini/Grok 讨论，作为实施 PoC 的参考线索，不宣称本轮逐仓安装实测；实际接口、许可证及商业分发边界在采用前核查。

| 项目 | 吸收设计 | 对应模块 |
|---|---|---|
| [Promptfoo](https://github.com/promptfoo/promptfoo) | 并排评审、断言、标注、回归 | M03/M08/M10 |
| [Parallel Code](https://github.com/johannesjo/parallel-code) | Diff、评审和采纳操作 | M05/M08 |
| [Daintree](https://github.com/daintreehq/daintree) | Review-first UI | M08 |
| [Docling](https://github.com/docling-project/docling) | 文档结构、来源定位 | M03 |
| [groundcheck](https://github.com/zhjai/groundcheck) | claim-grounding 研究 | M03 |
| [zhjai/agent-arena](https://github.com/zhjai/agent-arena) | evidence-first、交叉质疑 | M02/M04 |
| [LLM Council](https://github.com/karpathy/llm-council) | 匿名互评与综合 | M04/M05 |
| [macanderson/arena](https://github.com/macanderson/arena) | held-out、重复试验及回归 | M05/M10 |
| [mzkoch/agent-arena](https://github.com/mzkoch/agent-arena) | 多路执行可观测性 | M09 |
| [Orca](https://github.com/stablyai/orca) | Worktree/终端与 Diff 体验 | M08/M09（非必需） |
| [MCO](https://github.com/mco-org/mco) | CLI adapter 和执行抽象 | M01/M09 |

优先做独立小型 PoC、记录采用/不采用理由，吸收接口设计与验证方法，不将多个仓库直接拼装，不默认任何代码可商业复用。

## 18. 开发授权与交接

本规范为已通过产品方向的实施蓝图，不自动授权修改主工作区、安装软件、扩大权限、云端传输真实资料、采购模型、推送或部署开发结果。下一步建议由 ZCode 在新分支启动 Phase A，先做基线及独立预审，提交 Phase A 详细任务清单与验收矩阵；可使用 Arena 自身进行只读方案赛马，但不能以 Agent 一致意见替代实测。

阶段退出必须生成：
- 变更及架构决策记录（ADR）；与本规范偏差及批准理由。
- 独立测试证据索引、真实验收报告、遗留问题与风险。
- 使用说明、配置迁移与回滚指引。
- 模块需求 M01–M10、缺陷 B01–B09、验收 G01–G08 的追踪矩阵。

最终原则：优先交付可验证、可复核、可直接使用的结果；先让用户实际愿意长期使用，再讨论订阅商业设施。
