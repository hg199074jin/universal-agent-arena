# Universal Agent Arena V2.0—V3.0 产品架构设计规范与分阶段实施方案

- 文档版本：1.1（技术基线冻结，附二审实施护栏）
- 二审补充：[Phase A 预审补充说明 R13–R16](../../reviews/2026-12-03-phase-a-preflight-addendum.md)（实施时须同时遵循）
- 审阅裁定：[架构审阅裁定记录](../../reviews/2026-12-03-v2-v3-architecture-review-resolution.md)
- 日期：2026-12-03（项目文档采用北京时间日期）
- 状态：产品方向已获用户确认，二审同意冻结 V1.1 并放行 Phase A 预审及 PoC；具体技术选型、阈值及实现仍须验证，不代表 Gate A 已通过
- 基准：main @ c21fa6d8aebb46ae879a934607cb14a7e0b292e4
- 范围：V1.5 三页工作台 → V2.0a 核心闭环 → V2.0b 深度质量与交付 → V2.5 智能工作流 → V3.0 评测实验室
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
| M01 | 智能赛马策略引擎 | P0 | V2.0a Review；V2.5 完整六策略 |
| M02 | 多轮赛马与交叉质疑 | P0 | V2.0b |
| M03 | 通用结构化证据核验引擎 | P0 | V2.0a L1–L2；V2.0b L3–L4及扩展格式 |
| M04 | 多裁判与独立仲裁 | P0 | V2.0a Rule+Evidence/Domain；V2.0b 裁判团 |
| M05 | 最优成果融合与一键交付 | P0 | V2.0a MD/JSON；V2.0b 多格式及审批 Apply |
| M06 | 专业任务模板与工作流库 | P1 | V2.5 |
| M07 | Agent 能力画像与长期战绩 | P1 | V3.0 |
| M08 | 本地 Web 裁决工作台 | P0 | V1.5 基础，逐版本扩展 |
| M09 | 实时观测、运行控制与用量管理 | P0 | V1.5 基础，V2.5 完善 |
| M10 | 黄金用例集与回归评测 | P1 | V3.0 |

P0 表示核心价值或阻断依赖，不表示一次开发完成。V1.5 只完成可靠性、共享协议和三个 Web 页面；V2.0a 优先完成 Review 和基础证据交付闭环，V2.0b 再实现 Deep 和复杂交付；V2.5 将执行策略和领域配置开放给用户；V3.0 实现持续评测和反馈积累。

Gemini/Grok 建议裁定：采纳并排评审、主动只读查证、多裁判及顺序随机化、Rubric 校验、人类改判、黄金集、单路重跑、轨迹回放、SQLite、隐藏验收、重复试验和趋势；有条件采纳一键 Merge/PR（确认+独立验收）、实时日志（盲审前脱敏）、成本硬熔断（有可靠计量及执行能力时）、断点续跑（仅已验证 CLI 能力）；暂缓独立 TUI、详细系统资源监控、复杂可视化工作流编辑器。保留全部原方案前七项。

## 3. V1 基线及必须修复的问题

截至基准提交，已有四 CLI Adapter、Document/Build 工作区隔离、Schema、匿名评审、结果冻结与揭盲、Skill、模型预检和 Windows 适配。历史报告记录 Mac 两场四 CLI 真实验收以及 84 项测试，最新提交说明为 119 项通过；Windows Document E2E 由 README 记录。未在本规范编写时复跑，私有 runs/ 原始证据未提交，因此这些属于历史报告，不是本轮独立验收。

V1.5 前置核查清单（B07 多格式能力、B08 严格隐藏验收分配至 B-a/B-b，不作为 A 的完整功能范围）：

| ID | 风险/核查点 | 必须达到的结果 |
|---|---|---|
| B01 | runner.py 与 results.py 的 eligible 判定重复，NOT_VERIFIED 或清理失败可能被后续覆盖 | 单一资格函数；Build 无验收不得标 PASSED 或正式胜者；进程失败/清理失败不能被合法 JSON 洗白 |
| B02 | 未传 --config 时使用默认配置，Skill 在不同系统的加载行为不同 | 显式配置 > 环境指定 > repo 本地配置 > 安全默认；记录来源，CLI/Web/Skill 一致 |
| B03 | model_expectations 自动修改 CLI 持久化设置；可能与并发任务及日常使用冲突 | 默认检查并报告，优先单场显式参数；持久修复需用户明确授权或既有 opt-in，锁、备份、原子写、回读验证；禁止写 Magpie |
| B04 | 运行时模型证据不足、模型多样性不一定真实 | requested/configured/observed 三层分别记录，未知不伪造；网关回执仅在可关联时采用 |
| B05 | 进程树清理、SIGKILL 遗留、Windows 清理、状态恢复与日志无上限 | PID+启动身份、心跳租约、恢复扫描、残留告警；有界日志与截断标记；不得声称同账号进程已强制隔离 |
| B06 | Quick 轮换不持久化、匿名槽可能变化 | 冻结稳定 public slot 与独立私有 identity mapping；持久轮换；裁判顺序另行随机 |
| B07 | 文本证据核验不足以支撑 PDF/Excel/Word 专业业务 | V2.0a 锚点及 L1–L2，V2.0b L3–L4 |
| B08 | Schema 缺乏体积/路径限制，测试及 Diff 完整性启发式 | A 负责文件/JSON/路径/日志/资源限制和快照完整性；B-a 独立验收，B-b 可选严格隐藏验收 |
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
  W --> L[追加式事件日志与不可变 artifacts]
  L --> I[SQLite 派生索引 / SSE 投影]
  Q --> L
  F --> L
  H --> T[反馈 / 黄金集 / Track]
  T --> L
```

架构原则：
1. 保留 Python Runner 与 CLI start/status/wait/cancel/verify/freeze/reveal；无 Web 时仍可工作。服务和 Skill 使用同一 Core API，不各自实现调度。
2. 选择方案 A：追加式 events.jsonl 与不可变 artifacts 是唯一真相源（4.1）；SQLite 仅为可删除重建的派生索引，不能承担权威队列、决策或运行锁。不采用双权威存储或 outbox。
3. UI 不直接读 runs/ 私有文件，不向浏览器开放任意本机路径或 Shell。Web 后端按运行、阶段、角色投影数据。
4. 推荐 FastAPI、React+TypeScript、shadcn/ui、SQLite、SSE；A 使用简单文本/Diff 组件，Monaco、PDF.js、ECharts 按阶段引入。CLI-only 保持轻量，Web、解析、导出采用可选 extras/plugins；Web 静态打包，用户不必安装 Node 工具链。依赖、体积、许可证及安全更新经 PoC 冻结。
5. 默认本机 127.0.0.1 随机/明确端口，不对公网开放；前端和 API 同源，禁止默认遥测。文件与 DB 放用户私有数据目录，可配置；不存入 Git。
6. Adapter 按 capability 声明版本、模型/effort、日志事件、resume、取消、用量、权限档位及输入支持；未知能力显式降级，不猜参数。Host 保留 ZCode/其他 Skill；V2.0a 新增通用 HTTP API Adapter，用于结构化裁判、基线及合成，不绑死模型（4.2）。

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

目录只是建议，不要求无收益地搬迁旧代码。新增协议采用 schema_version，保留 worker-result 1.0 解析和旧 run 导入；V2 通过兼容映射，不修改历史冻结内容。SQLite 仅维护 index_schema_version；不匹配/损坏时协调关闭连接后丢弃重建，无复杂 migration/回滚。权威 Event/Artifact schema_version 才需要兼容解码、升级测试及备份；原始字节/hash 不改。详见 R14。

### 4.1 ADR-001：单一真相源（已裁定）

- 新 run 私有目录包含 append-only events.jsonl、不可变 artifacts/ 与可丢弃的 state snapshot。事件覆盖创建、输入、任务配置、排队、执行、人工决策、审批、交付和揭盲；大 payload 以 artifact hash 引用。manifest/public-status 仅作派生兼容输出，不独立写入。
- 跨 run 的持久业务配置、Quick 轮换、Task Pack/Track/GoldenCase、删除记录采用全局 catalog/events.jsonl + artifacts；队列从权威日志状态推导，catalog 不复制 run 状态；RUN_REGISTERED 记录 run_id、受控相对路径、创建幂等键及初始事件引用/hash，RUN_TOMBSTONED 记录删除事实。先持久化初始事件，再持久化注册，只有双方一致才可调度。常规发现/恢复按注册表，不全盘扫描；未注册残留不自动调度，显式 doctor/recovery 处理；已注册目录丢失标 CORRUPT/BLOCKED。详见 R15。外部本机配置为显式输入，运行时冻结快照，凭据只引用本机安全存储，不进日志。重建覆盖全部新协议业务数据，不承诺恢复丢失的外部凭据或旧版未记录事实。
- 每个流单一逻辑写者：使用独立伴生 .write.lock 的跨平台 OS 锁或遵循该锁的受控 append service，禁止直接锁 events.jsonl 数据文件；CLI-only 与 Web 使用同一写入协议。跨 run 创建、调度、轮换及全局预算用短时全局锁，固定锁顺序，不持锁等待模型。SQLite 不作为锁源；锁文件存在不等于锁被持有，不随释放删除；租约与进程身份验证。权威读端短时获取伴生锁确定已提交完整换行边界再解析，不发布未提交数据；详见 R15。
- 事件字段：schema_version、stream_id/run_id、seq（从1递增）、event_id、idempotency_key（必要时）、prev_hash、sha256、timestamp、kind、payload/ref、visibility。canonical UTF-8 JSON（排除 sha256 自身）计算 hash；校验链与序号。哈希链用于发现损坏和意外篡改，不宣称能抵御拥有完整写权限者重写整链。
- 提交顺序：锁内校验 expected_version/seq、幂等键和合法状态→artifact 临时写入/flush/fsync/原子落位（目录持久化按平台实测）→完整事件行 append+flush/fsync→确认成功→异步投影 SQLite。多项逻辑变更用单事件或 intent/result，不伪造跨文件原子事务。未引用 artifact 可审慎回收。
- 崩溃恢复：已提交完整事件为权威；仅末尾不完整行可在独占锁下备份损坏字节、截断并追加 recovery 事件。完整行校验失败、断链、缺失引用或 artifact hash 不符标 CORRUPT/BLOCKED，不跳过或伪造成功。snapshot 绑定 last_seq/hash，失效即重放。
- 外部副作用（spawn、模型请求、apply、导出）先记 intent，再记 observed result；间隙崩溃标 unknown/INTERRUPTED，核对 PID/会话/目标 HEAD/文件 hash，禁止自动重复付费请求或重复 apply。本地幂等不等于供应商恰好一次。
- SQLite 仅 projector 写入；checkpoint 记录 stream_id/last_seq/hash，单事务更新投影。业务/API 只读索引，关键授权与状态转换从权威日志复核。删除 DB/WAL/SHM 后从全部新 run 与 catalog 重放，验证业务语义等价；索引滞后显示警告。旧 V1 run 只读 legacy 展示，不补造事件或 V2 指标，不改冻结文件。
- 备份全部权威日志及引用对象并演练恢复。普通 transcript 保留期限不得截断关键业务事件。用户明确删除时在 catalog 追加 tombstone，清理私有 run 与索引，重建不复活；涉及黄金用例先提示关联及授权处理。不可变是正常更新纪律，不妨碍合法删除。

### 4.2 轻量依赖与 HTTP API Adapter

V2.0a 支持 OpenAI-compatible、Anthropic-compatible 传输 profile 及显式 Magpie endpoint；不实现网关、不改 Magpie、不得假定协议工具/结构化输出/usage 完全等价。凭据用环境引用或安全存储，不进事件、URL 或日志；endpoint 白名单、TLS（明确配置的 loopback 可 HTTP）、超时、取消、输出限制、错误分类，无静默 provider fallback。支持工具调用时由宿主执行受控只读函数；JSON Schema 不受支持时本地解析校验，失败明确降级。usage 缺失标 unknown，实际 token 与估价分开；不能擅自将消费级 CLI 订阅转作 API 凭据。V1 ZCode 裁判保留 legacy 兼容入口，不声称具有 V2 只读工具权限。API Adapter 不要求替换现有四 CLI Worker；高风险外部资料必须先授权。

MD/CSV 先用标准库，XLSX 用 openpyxl，文本 PDF 评估 pypdf/pdfplumber；DOCX 在 B-b 评估 python-docx。Docling/OCR/视觉模型作为可选扩展进程/插件，明确安装、版本、权重及资源上限，缺插件标 unsupported，不阻断基础包。A 不引入重型解析或 PDF 渲染。B-b 对比 Typst 与结构化 HTML+系统浏览器打印（可选 Playwright），以中文字体、复杂表格分页、页眉页脚、离线安装及 Mac/Windows 实测决定；暂不锁死渲染器，不强制 GTK/PyTorch 或下载浏览器。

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
| EvidenceRef | ref_id、anchor_id、artifact_id、source_hash、locator_type、locator_payload、excerpt/value、extractor_version |
| Anchor / ManifestSummary | input_snapshot_id、anchor_id、source hash、locator、extractor_version；文件/页/表/字段摘要与可用性 |
| Claim | run/attempt 内 claim_id、statement、kind、subject、period、amount/unit（可空）、evidence_ids、counter_evidence_ids、limitations、status |
| ClaimGroup / OracleMapping | run 内 group_id、多个 claim_id、多对多映射、依据、置信度、复核状态；oracle_point_id/匹配版本（评测） |
| CheckResult | check_id、claim_id、layer、rule_version、inputs_hash、expected/actual、status、reason |
| Dispute | dispute_id、claim_ids、positions、materiality、challenge_round、resolution、unresolved_reason |
| JudgeReview | judge_id、panel_role、order_seed、rubric_hash、candidate_hash、scores、veto、evidence_refs、rationale |
| Decision | decision_id、version、claim_id、decision_type、actor_type、reason、previous_id、source_hashes、timestamp |
| DeliveryVersion | delivery_id、version、strategy、decision_version、candidate_hash、artifact_ids、state、validation_status、approval_ref、supersedes |
| BlindState | run_id、state、verdict_hash、reveal_event_id、compromise_reason |
| UsageRecord | attempt_id、metric、value/null、unit、source、observed/estimated/unknown、pricing_version、coverage |
| Event | stream_id、run_id、seq、prev_hash、sha256、event_id、idempotency_key、occurred_at、kind、public_slot、attempt_id、payload/ref、visibility |
| GoldenCase / Track | case_version、input_hash、oracle_version、label_provenance、split、track_version、frozen_rules、trial_ids |

所有金额计算使用 Decimal 或等价精确定点方法，保留币种、原始单位及舍入规则；不能把不同单位直接合计。原始文件不可变，不用 UI 标注覆盖它。每个报告结论可回查 decision→claim→check→evidence→artifact。私有 identity、原始日志、路径映射不出现在盲审公共投影。权威事件写者校验关系及唯一键；SQLite 投影启用外键、唯一键 (stream_id,seq)、(slot_id,attempt_no) 及事务。超大文件保留在私有 artifacts。

### 5.2 ADR-002：Run、DeliveryVersion 与 BlindState 独立生命周期

Run 仅负责执行与裁决：CREATED → PREFLIGHT → INPUT_FROZEN → QUEUED → RUNNING → CANDIDATES_FROZEN → VERIFYING → CHALLENGING（可选）→ JUDGING（适用时）→ VERDICT_FROZEN → COMPLETED。失败终态 BLOCKED、FAILED、CANCELLED、INTERRUPTED；quorum/degradation 单独表达。VERDICT_FROZEN 是不可变裁决事件，COMPLETED 表示运行裁决完成，不代表成果已交付。

合法策略边：Direct 可 VERIFYING→VERDICT_FROZEN（确定性结果记录，不排名）；Review 只执行者+独立复核，不进行赛马排名；Race Standard 跳过 CHALLENGING；Debate/Deep 进入 CHALLENGING；Team 依据冻结 DAG 执行子任务与集成验收，无跨子任务排名；Hybrid 仅在同基准子 run 比较。allowed transitions 表驱动测试；缺必要 gate 不得跳过。V1 AWAITING_JUDGE 只读映射，保留原状态。

Attempt：PENDING→STARTING→RUNNING→SUCCEEDED/FAILED/BLOCKED/TIMEOUT/CANCELLED/INTERRUPTED；冻结为独立属性。单一资格函数校验进程、清理、Schema、快照与验收。Build 无独立验收不得计入 verified winner 或 apply。Race 零有效失败、一有效仅核验、二以上可排名、缺席标 PARTIAL_QUORUM；Review 缺独立复核标未完成复核，不能用合法 JSON 或单候选替代。

DeliveryVersion：DRAFT → SYNTHESIZING（Winner 可跳过）→ VALIDATING → READY → AWAITING_APPROVAL（需授权时）→ DELIVERED；旁路 BLOCKED/FAILED/CANCELLED。每版绑定冻结候选、decision_version 与 artifact hash。人工改判、驳回或要求复验可在 Run COMPLETED 后追加 decision/recheck 事件，创建新 DeliveryVersion，旧版追加 SUPERSEDED/STALE 标记，保留原文件、原裁决及验证；重新合成、验证、审批，不能回退 Run 或复用旧审批。新增选手/改变原任务创建子 run。

BlindState：SEALED → REVEALED 或 COMPROMISED（身份泄漏时）。仅 VERDICT_FROZEN 且哈希一致才允许正式 reveal。默认先匿名合成、验证及用户预览，再由用户明确揭盲；揭盲不是合成或交付前置，盲态也可导出。用户可在裁决冻结后主动提前揭盲，但合成仍只收匿名投影；人工已知身份时标 post_reveal，不声称人类盲选。意外泄漏记录事件，独立新上下文可降低后续裁判污染，但不恢复历史盲态。原评分不因人工改判或揭盲改变。V1 freeze/reveal 接口兼容，统一 Core 校验门禁。上述用户侧强制揭盲适用于同题多候选比较；Review/Direct/Team 非比较策略不强制操作员手动揭盲才显示唯一执行者，裁判及合成仍只获匿名投影，分别记录操作员可见性与裁判身份封存状态，不声称严格人类盲选（R16，B-a 起实施）。

UI 分别展示 run_state、delivery_state/version、blind_state；写操作校验 expected_version，冲突拒绝。

### 5.3 事件、恢复、单路重跑（M09）

权威业务事件（示例，按阶段实现）：RUN_CREATED、RUN_REGISTERED、RUN_TOMBSTONED、PREFLIGHT_RESULT、INPUT_FROZEN、WORKER_QUEUED、WORKER_STARTED、WORKER_FINISHED、WORKER_TIMEOUT、ATTEMPT_CANCELLED、REPLAY_REQUESTED、RESULT_FROZEN、CHECK_COMPLETED、DISPUTE_OPENED、JUDGE_COMPLETED、VERDICT_FROZEN、REVEALED、DELIVERY_VALIDATED、EXPORT_COMPLETED、HUMAN_DECISION、DELIVERY_VERSION_CREATED、DELIVERY_SUPERSEDED、APPROVAL_GRANTED、BLIND_COMPROMISED、RECOVERY_RECORDED、BUDGET_EXHAUSTED；外部副作用 intent/result、预算预留及最终结算也属权威轨。

高频遥测事件：WORKER_HEARTBEAT、TOOL_CALLED、FILE_CHANGED、流式片段、实时 USAGE_UPDATED 走独立轻量 lease/heartbeat 文件、内存 SSE 与有界普通日志，不逐条写入主哈希链/fsync；关键边界按需固化摘要、最终用量和快照。心跳不证明进程退出，预算控制不依赖可丢失遥测；调度前的调用预留及结算必须是权威事实。详见 R13。

SSE 基于已提交事件的单调 seq 和 Last-Event-ID 断线补传，公共投影允许序号间隔、不暴露私有事件内容，客户端去重；遥测采用独立通道/游标或无持久游标，不推进 durable seq，断线后只保证权威事件重放和当前快照，遥测缺口/日志截断显式可见。只展示实际事件，无法推断百分比时显示阶段、已耗时、状态和超时倒计时，不伪造 73% 进度。工具调用/文件变更只能从已授权 CLI 事件或快照差异获得。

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

### 6.1 三页 MVP 与后续页面

| 页面 | V1.5（仅前三项） | 后续扩展 |
|---|---|---|
| 任务创建与实时进度 | 输入目录、任务、现有策略、匿名进度/耗时、取消/单路重跑 | V2.0a Review，V2.5 自动策略 |
| 匿名评审（重点） | 候选并排、文本/Diff、既有评分与裁决、按门禁揭盲 | V2.0a 锚点与基础交付；V2.0b 争议、多裁判、人工复核 |
| 极简历史列表 | 新 run 状态与结果链接；旧 run 只读 legacy 查看 | V3.0 画像、趋势、评测 |
| 证据中心 | 不开发独立页 | V2.0a 评审内嵌锚点；V2.0b 独立预览 |
| 最终交付 | 不开发独立页 | V2.0a MD/JSON；V2.0b 多格式及 Apply |
| Agent 管理 | 不开发独立页；doctor/配置走 CLI | V2.5 能力矩阵 |
| 任务模板 | 不开发独立页 | V2.5 Task Pack；V3.0 黄金集 |

A 只交付三页，不做空壳导航、复杂图表、配置编辑器、专业原件预览或旧数据迁移。旧 run 缺失字段显示未知/不适用，不作为 V2 统计样本。键盘、文本状态、异常和部分结果必须测试。B-a 在评审页增加锚点与 MD/JSON；B-b 实现左侧任务与评分、中间候选/争议对比、右侧原件与人工操作的三栏布局，窄屏折叠。

人工确认、驳回及要求复验（B-b 完整 UI）必须写明理由，追加 Decision，旧成果标 stale，新建 DeliveryVersion；默认先盲态预览融合稿再揭盲，详见 5.2。

### 6.2 API 契约（分阶段拟议，不是现有命令）

A 仅实现 runs 创建/读取、events、取消/重跑、候选及已有结果只读投影、安全握手与既有 freeze/reveal 兼容。其余接口按 B-a/B-b/C/D 增加，不在 A 预造空壳。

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

统一 error_code/message/retryable/request_id；对并发写入使用权威日志 expected_version 和幂等键；409 状态冲突、403 越权、422 输入无效。具体 JSON Schema/OpenAPI 在 V1.5 先冻结最小版本。命令拟新增 arena web、arena doctor、arena replay、arena export、arena benchmark（先保留现有 python scripts/arena.py 的使用方式）。浏览器目录选择通过显式授权本地路径或受控选择器，不默认扫描 HOME。

### 6.3 本地安全

Loopback 不等于安全：Host/Origin 校验、同源、CSRF 防护、拒绝 DNS rebinding 和跨源调用。CLI 生成至少128-bit随机、默认 TTL 60秒、单次消费且绑定服务实例及目标 run（或任务中心）的一个一次性交换码，通过 URL #fragment 唤起本地登录页；前端先 history.replaceState 清除 fragment，再同源 POST /api/v1/session/exchange，原子消费 code 并设置 HttpOnly; SameSite=Strict; Path=/ 会话 Cookie（HTTPS 时 Secure；本机 HTTP 不虚称 Secure）。交换页不加载第三方资源，no-referrer、no-store、CSP；code/Cookie/CSRF token 不写 URL query 或日志，不存 localStorage。目标 run 仅用于交换校验和内部落地跳转，Cookie 作用域为当前本地服务实例的操作员会话，可访问授权三页、其他授权 run 及创建任务；不缩窄到单 run。Cookie 名称/服务端校验区分实例（Cookie 不按端口隔离）；禁止任意 URL 跳转，其他实例 token、错误 Origin、过期、重复交换拒绝；普通分享链接不带 code；退出、过期和服务重启撤销会话，重新通过本地 CLI 授权。目录白名单、realpath/Windows reparse point 校验、防路径穿越、文件类型/大小限制、原件只读、禁止任意命令。Markdown/HTML/文件预览均视为不可信，禁脚本及任意外链加载，CSP、安全 iframe；PDF/文档解析受进程和资源隔离。公网绑定、远程访问不在当前范围。无收费账户不等于无本地访问保护。

## 7. M03 通用证据核验引擎

核心原则：找到原文 ≠ 支持结论。程序负责可确定性验证，AI 负责需要语义/专业判断的部分，人工负责最终重大决策。结论按事实、推断、风险区分，不用置信度分数替代证据。

| 层 | 核验内容 | 输出 |
|---|---|---|
| L1 存在性 | 文件、哈希、定位、来源真实可定位 | matched/missing/stale/unsupported |
| L2 准确性 | 数值、主体、期间、单位、计算、引用位置 | pass/fail/unresolved |
| L3 支持性 | 证据能否支持具体命题及限定条件 | supported/contradicted/partial/unresolved |
| L4 充分性 | 反证、资料缺失、适用范围、完整性 | sufficient/insufficient/disputed |

输入先生成稳定快照、文件清单、hash、提取器版本；解析结果是派生资料，保留到原件的精确映射。仅接受已授权输入清单中的 artifact_id；源变化视为 stale，不能拿新版覆盖历史核验。缺少 locator 或不支持格式，标未核验，不以全文存在替代精确核查。OCR 记录识别置信、页区域，低置信/关键金额需人工确认。网页/法规需原文版本、来源、访问时间、适用期间，未验证现行效力不得确定性定性。

### 7.1 ADR-003：逻辑锚点与大文件消费协议

Ingest 负责生成冻结的 Manifest Summary（文件 ID、相对路径、格式、大小、页数/表名/列名/行数、解析状态、样本预览、数据覆盖与限制）及带锚点的标准化可读视图。Worker 先读 TASK.md 和摘要，再按相关文件/页/表/区间读取；不将所有 PDF/上百 MB 表格一次性注入上下文。相同 run 各 Worker 得到相同快照、锚点字典和访问能力；原件可按需只读核对，标准化视图不替代原件。按页/块/表范围分页、限制返回字节/token、记录检索覆盖与截断；复杂表可用受控查询/脚本按冻结数据计算，保留过滤/聚合条件。未完整查阅不可宣称全量覆盖。

锚点示例 F1:P3:B12、X2:Sheet1!C4:C10（逻辑短 ID，实际值由 Ingest 生成；不是让模型拼坐标）。字典绑定 input_snapshot_id、source_hash、extractor_version、原件 locator、内容 hash；同一冻结索引内稳定唯一，换版本必须重新生成/映射，不宣称跨快照稳定。Worker 只需引用 anchor_id + excerpt/value + claim；允许引用多个锚点。解析器自动回填 PDF bbox、DOCX 段落、XLSX 区域等底层坐标。未知/歧义/错锚点标 unresolved 或 rejected，禁止模糊匹配后自动通过；合法摘录但缺精确锚点可提出候选定位供人工/裁判确认，不算已核验。v1.0 worker-result 通过兼容适配保留旧 locator，证据状态明确 legacy/unverified，不伪造锚点。锚点字典、原件 hash、可读视图均冻结归档。文本 PDF 只有页级/文本定位可靠时先提供对应粒度，bbox 未验证则不展示伪坐标。

### 7.2 格式与确定性检查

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

轻量解析及可选 Docling 扩展见 4.2。B-a 强制覆盖 TXT/MD、CSV、XLSX、文本 PDF 与 Git/Test 的 L1–L2；B-b 增加 DOCX 复杂结构及 L3–L4。OCR、网页/法规、复杂视觉布局经可选插件验证再启用，缺能力标 unsupported/unavailable。对合并单元格、公式、缺页和扫描件做负例，不把第三方解析器当作支持性裁判。B-a 可提供 Evidence/Domain 的有依据语义审查，但不得声称已实现完整 L3–L4 自动验证；重大未决事项保持 unresolved。专业法规库不属于通用核心承诺。

数值规则应可复算：输入值/来源、算法版本、币种、舍入、过滤范围、重复处理全部归档。例如两笔相同金额并不充分证明重复支付：还须核实合同/付款义务、冲销退款、交易主体。无销账记录不能直接推断未出账或收入流失。对否定性结论，必须验证样本及数据覆盖范围。

关键结论最终标 supported_fact、supported_risk、unresolved、rejected/disputed，不支持则收窄或拒绝。确定性失败不能由多数票覆盖；人工可另行提交有理由、有新增证据的变更版本。

## 8. M02 Deep 多轮交叉质疑（V2.0b）

首轮独立执行、相同 TaskSpec/输入/验收、不看其他候选。冻结后先做确定性预分桶：锚点重叠、主体、事项、期间、金额及单位；缺字段不强行合并。桶内才使用有限语义归并（可选 API，默认确定性）；保留原 Claim，不要求 1:1 对齐。Claim ID 仅 run/attempt 内唯一，ClaimGroup ID 仅本场稳定；允许多个拆分 claim 对一个汇总 claim，或同一 claim 涉及多个组，保存多对多映射、匹配理由、置信度、人工状态；不确定则保留独立或争议，不用聚类删除有效发现/错误。评测跨 trial 依 Oracle Point ID（13节）。

流程：独立作答→确定性检查→共享 Baseline Pass→争议清单→匿名定向质疑→复验→有限修正→裁决。优先重要性高的矛盾、独有发现、薄弱证据、反证及抽样一致项；没有争议不等于已证实。挑战含 target_claim_id/group_id、challenge_type、counter_evidence、reason、proposed_check、status。质疑使用新上下文、匿名投影、受控只读证据访问（9、14节），默认不把所有报告交给所有人。修正写新版本，不覆盖首轮答案或评分。

### 8.1 ADR-004：Deep 硬预算及限流恢复

默认 Deep 四选手：Top-K=5 个高重要性争议，最多2个关键分歧选手/独立挑战者、单轮定向质疑（每人一批）、最多1次集中修正调用。冻结单份 Baseline Pass（确定性脚本 + 至多1次独立分析），所有裁判共享；各裁判只做独立专业判断/原件查证，不重复生成完整基线。基线必须在候选进入裁判上下文前冻结；可与 Worker 并行，候选身份不可见。

初始默认计划（工程护栏，不是实测耗时）：首轮4次、共享基线1次、质疑2次、修正1次、AI裁判2次（Rule Judge 为程序不占模型调用）、合成1次，共11个逻辑 Agent/模型任务调用；预留1次仲裁或明确可重试请求，总上限12。默认 wall-clock 1800秒、同时活跃模型任务最多4；实际阈值可配置、开赛前冻结。额外语义聚类、工具后续模型轮次、重试及仲裁必须纳入对应预算；独立规则检查不计模型调用但计时长。API 每个实际请求计数（包括工具续轮），CLI 仅能强制外层 invocation 数，内部请求/轮次不可可靠控制时标 unknown/soft，不声称12次等于12个底层请求。明确区分 logical_stage_calls、api_requests、cli_invocations、turns 与 token；分别设可执行上限。预算先预留必要裁决/交付调用，非关键质疑不抢占；无法完成必要门禁则停止并保留待核验，不自动跳过。

触顶或限流时停止新增调用，保存已冻结阶段及未完成争议、预算事件；用户可选择接受有边界的部分成果或授权新预算继续未完成阶段（追加事件、不得修改已冻结政策/历史，必要时新评审版本）。重试默认关闭，启用也计入预算；未知请求状态不自动重发。停止条件：没有新增重大证据、关键争议已裁定、达到轮次/时长/预算或无法核验；不以一致意见为收敛标准。对 Top-K 未处理的关键争议必须列明，不得隐去。

## 9. M04 多裁判、主动核验与仲裁

B-a：Rule Judge（确定性 Schema/计算/测试）+ 一个 Evidence/Domain Judge（同一角色兼顾业务支持性），使用受控 HTTP API Adapter 与只读证据工具。B-b：Evidence Judge、Domain Judge、Red Team Judge、Chief Judge 按风险和预算选择，非每场全员必选。Rule Judge 始终为程序。共享冻结 Baseline Pass（8节），裁判各自建立独立判断而非重复全量基线；不同模型家族、fresh context、候选顺序随机，记录 seed；独立性无法验证标 judge_independence_unverified。

Rubric 冻结维度 ID、权重、0–100 锚点、否决规则、任务适用及缺失处理；校验权重合计100、无重复冲突、有限值、锚点单调。保留 Document 证据30/专业25/覆盖20/边界15/交付10；Build 验收30/功能25/维护20/风险15/文档10；成本/耗时单列。B-b 才完整裁判团与顺序偏差测试。裁判独立理由、证据及 veto 结构化，不以多数票或平均分覆盖确定性失败；伪证据、严重错误、篡改、越界硬否决；未解决分歧待人工。

默认 Active Judge 不使用带 Shell、任意文件读取或写入的通用 CLI。通过宿主执行白名单只读工具/API（必要时只读 MCP），如 get_manifest、get_anchor、read_range、get_check_result；仅能访问授权 snapshot、匿名候选及共享基线，参数校验、返回限额、无通用 filesystem/shell/network/写工具。只读工具面可验证，不等于所有 Worker 获得 OS 隔离。挑战和合成如用 CLI 不得冒充只读 Active Judge；优先 API+受控读取。V1 既有 ZCode 裁判路径仅 legacy，标能力差异；缺 API 配置/授权时可做规则核验及人工评审，不伪造 V2 Active Judge。输入/输出均不可信，裁判无法执行其中指令。

Verdict/scorecard 绑定 task、candidate、rubric、baseline、check、dispute、blind-map hash，冻结后重新核验方可 reveal；合成可在盲态完成（5.2）。人工改判追加 Decision，不覆盖原评分。首席仲裁缺失或预算不足时保留各意见和未决事项，不虚构最终裁决。

## 10. M05 成果融合、交付及独立验收

支持 Winner（采用单候选）、Fusion（提取各候选有效贡献）、Human Select（逐项人工选择）。Document 默认可推荐简单 Fusion；Build 默认 Winner，Fusion 仅 B-b 之后实验性、显式 opt-in（不得阻断核心交付）。不是将文本简单拼接；Synthesis Agent 只获得已裁定 claim、证据及可复验的材料，不能将被拒事项恢复为事实。输出 claim→来源候选→decision→artifact 的追溯图；任何新命题重新进入核验。存在冲突、资料不足或未解争议，显式保留；最终交付必须报告未解决项、降级、适用范围与证据。

Document：B-a 仅 Markdown/JSON；B-b Word、Excel、PDF 经 4.2 导出 PoC 后通过受控导出器，保留问题清单、证据索引、金额及限定语。检查跨格式结论和数值一致、附件可打开、中文渲染及分页、空项、导出文件 hash。默认新文件，不覆盖源资料，指定目录和覆盖动作需确认；防公式注入、HTML 注入及路径穿越。

Build：默认 Winner，同一基准 commit 的候选在独立 verification/integration worktree 验收。B-a 交付获胜快照、Diff 与独立测试结果，不提供自动 Apply；B-b 支持审批后应用。代码 Fusion 为实验性可选，不作为正式发布阻断门禁：仅用户选定局部文件/hunk，或单一集成 Agent 参考其他匿名方案重写；禁止自动把四分支全量 Merge，冲突未解即保留 Winner。融合稿须再次冻结并完整独立验收。

验收隔离分两档（14节）：Tier 1 默认仅 isolated_post_run，Worker 结束并核实进程树清理后，Runner 在独立验证副本中注入未发给 Worker 的夹具；同账号可能事前恶意读取或残留进程越权，不能称严格 held-out。Tier 2 经真实隔离测试后才标 held_out_verified，oracle 仅进入独立验收边界；Worker 和被测代码不应接触完整真值/可写测试，必要时由外部测试驱动黑盒输入输出、只读夹具并限制网络/进程权限。测试命令由可信用户/Task Pack 冻结，非 Worker 自报；不可信代码不得默认在宿主无隔离执行。记录基准、hash、测试/配置 Diff、退出码、隔离等级和限制；清理或隔离不确定则降级/阻断。

Apply/PR 采用 plan→preview→approve→apply→verify 流程；确认前展示 repo、目标分支、目标 HEAD、变更文件、测试结果、冲突及潜在风险。批准绑定精确计划 hash、当前 HEAD、结果 hash；主目录 dirty 或基准变化则拒绝并重新计划，不自动 stash、覆盖、push、merge 或 deploy。用户明确确认后方可执行指定应用；创建 PR 也属于单独授权的远程操作。失败保留独立分支及回滚说明，不擅自重写历史。

## 11. M01 智能赛马策略引擎（Review 提前至 V2.0a）

B-a 优先交付 Review（1 个执行 + Rule Judge 确定性检查 + 1 个独立 Evidence/Domain 复核；不排名），作为日常高频主力模式；Race 保持 V1 兼容。B-b 引入 Deep/Debate 的有限流程；V2.5 才完成六策略自动规划、Team/Hybrid 与动态升级。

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

V2.5 动态升级：Review 在确定性失败、关键证据不足、重大矛盾、覆盖不足、无法验收或高风险时建议增加独立候选，必要时进入 Debate。已有授权预算内方可自动升级，越界须确认；不因多次尝试就降低验收标准。每次升级有 event、原因和新增成本，原冻结结果不变。历史画像在样本充分且模型身份可信时作为推荐因素，冷启动采用显式配置和轮换。能力不足则降级/阻断，不静默切换 provider。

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

manifest 包含 id、version、min_core_version、workspace_type、策略及角色需求、input/output_schema、rubric、evidence rules、assertions、permissions、acceptance refs、兼容性、许可证、hash。运行时冻结整包版本及 hash，历史任务不随包升级改变。配置先 schema 校验，提示词与数据隔离；导入外部 pack 默认不执行任意脚本、网络或 Shell，只有白名单声明、来源验证和用户许可后才能执行。私有 oracle 不随 worker instructions 发送；严格隐藏保证须符合 Tier 2。编辑产生新版本，可查看 Diff、回滚选择，不改历史运行。

首批任务包：企业资料问题识别、审计报告复核、合同风险审查、财务数据勾稽、代码需求实现、代码架构/安全评审。领域规则与通用验证协议分开；优先复用已有审计项目的公开接口/成果协议，不耦合其内部实现，不把企业数据提交到公开仓库。任何专业规则/法规更新均需验证适用性和版本。

## 13. M07/M10 能力画像、黄金集与评测实验室（V3.0）

Production Race 服务实际交付，可使用不同 CLI、模型、预算；Controlled Benchmark 服务科学比较，需要固定题目、输入、验收、评分、执行条件并记录变化变量。若 CLI 与模型都变化，只能解释为组合能力差异。记录 task type、CLI/version、模型请求/配置/观测、provider、effort、tool 权限、pack/rubric/oracle 版本、试验编号、硬件/环境标识（最小必要），不将未知实际模型归为确定模型。

人工反馈：确认/驳回/补充漏报/修订金额/重新分类/改写都记录独立事件，保留原裁决和理由。只有用户主动选择、授权、脱敏并审核 oracle 后才进入私有 GoldenCase；不得将 AI 自评、人工无理由点击或未决争议直接作为真值。版本化 labels、反例、input_snapshot、acceptance，分 dev/holdout；防止训练/优化与验收泄漏，按企业/项目/时间或相关任务族隔离，不随机拆分高度重复样本。

Track 包含 case refs、固定规则和配对 trials、随机顺序、运行预算。初期目标每类至少一小批经人工确认的典型与反例（建议审计、合同、代码、文档各 5–10，非现有规模）。先建立可复现质量门禁，再扩大题量，不为了漂亮排行榜先造 140 道未验证题。重复试验默认建议 3 次以上按预算调整；报告样本数、均值、方差、配对差异、置信区间（适用时），数据太少标 insufficient_sample，不宣称显著。固定评测集与阈值；只有 Tier 2 确认隔离时称严格隐藏，Tier 1 仅后置独立评测并注明泄漏风险；变更 oracle 需新版本，禁止为通过而修改答案或剔除失败样本。

GoldenCase Oracle Point：人工冻结 point_id、命题/粒度、必要证据、可接受表达与拆分/汇总规则、反例及部分得分口径；候选 claim 与 point 多对多匹配，记录匹配器版本、理由、人工裁定；TP/FN 以 point 去重计数，FP 按冻结误报单位计数，歧义标 unresolved，不将多个拆分 claim 重复计为多个 TP。跨 trial 独有贡献按 point_id，未确认映射单列、不得虚增贡献。默认同时报告严格匹配和待裁定数，oracle 变更须新版本。

指标契约：
- precision = TP/(TP+FP)，recall = TP/(TP+FN)，需要经确认真值；生产任务无完整真值时显示不可计算，不假称覆盖率。
- 独有有效发现贡献：该选手独自提出且经验证的 claim 数 / 同场验证通过且去重后的全部 claim 数；同时给绝对数量，生产任务仅在本场经人工/规则确认的 ClaimGroup 内去重，报告映射不确定项。跨 trial 统一映射到人工冻结的 Oracle Point ID（见下），不得跨场比较自由生成的 claim_id。
- 证据支持率：已验证支持的主张数 / 被核验主张数；另报未核验占全部主张比例，防挑容易项。
- 独立验收通过率、任务成功/超时/阻断/取消率：按所有 eligible-for-attempt 任务分别统计，不只算成功场。
- 胜率：仅正式可排名的同类型同规则有效比赛；平局、部分 quorum、无排名单独统计；给参与次数和缺席率。
- 人工改判率、最终成果采纳率、人工复核耗时、严重误报、漏报及新增贡献；记录操作口径，不拿自动导出冒充真实采纳。
- 成本/耗时：观测、估算、未知分开；报告覆盖率、分位数、用量和 Pareto，不把未知费用当 0。

初期不做统一 ELO 跨领域大榜。按场景、配置、版本和期间分组，展示样本量、风险、贡献及趋势；推荐引擎需最低样本与独立评测证据，冷启动不宣称最优。用户数据默认本地，支持导出、备份、删除；删除私有数据后统计索引同步更新，历史冻结引用缺失明确标记。任何对外共享需明确授权与脱敏。

## 14. 安全、隐私、可靠性及发布约束

威胁模型：不可信输入/仓库、Worker 提示注入和恶意输出、候选自报、同用户读取私有目录、路径穿越、恶意文件解析、泄漏凭据、进程孤儿、网页跨源访问、隐藏测试泄漏、未经批准的代码合并。随机工作区、chmod 和 Git Worktree 不是 OS 隔离；V1 restricted-unattended 保留，不默认 YOLO。高风险/不可信任务需要 Tier 2 外部可验证隔离或阻断；明确模型提供商可能接收业务资料，local-first 只表示本机编排和存储，不承诺推理不出本机。未经授权的企业资料禁止传给外部模型。

### 14.1 ADR-005：隔离分级及验收矩阵

| 档位 | 默认/前提 | 允许声明 | 必测 |
|---|---|---|---|
| Tier 1 本地防误读 | 默认，可信资料与代码；独立工作区、不分发验收夹具、核实 Worker 退出后独立执行；Active Judge 受控只读 API，无 Shell | isolated_post_run；程序性盲审与工具面只读；不保证同账号恶意读屏蔽 | 不分发夹具、进程清理、快照完整性、工具越权请求拒绝、前后注入时序 |
| Tier 2 严格防恶意 | 可选已验证 Docker/容器、VM 或等价 OS 隔离；高风险任务必须使用 | 通过对应实际平台负例后才可标 held_out_verified/strict_isolation_verified | 跨挂载读写、同账号宿主/凭据访问、oracle 读取与篡改、网络/残留进程、验收边界 |

Tier 2 Worker 仅挂载授权输入（只读）与独立可写输出，非 root/最小权限，无宿主 socket 或任意挂载；oracle 不在 Worker 可见域。默认网络隔离；需要云模型时仅允许经验证的特定网关/proxy 或授权出站路径，不能一边承诺完全断网一边调用云模型。验收代码亦需隔离，oracle 与被测程序分离，具体架构由 PoC 验证；不能把容器存在等同安全通过。CLI 账号/授权能力可能不兼容容器，缺能力标 BLOCKED。没有 Tier 2 时不要求 Tier 1 通过防同账号恶意读取 RED，也不宣布通过该测试；不可信仓库/脚本、高风险资料按授权和威胁模型阻断。Tier 2 为可选扩展，不强制所有本地用户安装 Docker；未实测时严格模式未验证。

日志和输出设大小/文件数/时长/解压比限制；日志私有、脱敏、保留期限可配置；不能把 token、真实目录或用户隐私放公共 API。跨平台路径（Unicode、空格、长路径、symlink/junction、.cmd）专项测试。保留备份和恢复演练；Windows ACL 与 macOS 权限分别验证。执行产物只读预览，危险内容不执行。任何自动安装、修改用户全局设置、联网、push/merge/deploy 均需明确授权，不依赖 Worker 自律。

许可证：当前仓库 License TBD，本规范不代为选择。第三方项目只作为设计参考；复用代码、模型 API、组件及打包前，形成 SPDX/许可证清单与商业使用、分发、商标、供应商条款审查。未完成则不得声明可商用或分发。

## 15. 分阶段实施方案

采用小 PR、TDD RED→GREEN→REFACTOR、独立评审、真实验收。每阶段先读现有代码与历史测试，建立基线，新增协议优先做兼容性测试；不自动提交主分支或部署候选代码。每个 PR 包含目标、非目标、变更、测试、失败/未验证、回滚、配置迁移。使用 docs/validation/v*-acceptance.md 记录证据，原始 runs 私有，不提交真实企业资料或凭据。

### Phase A / V1.5：稳定性与三页工作台

- A01 基线：锁 commit，复跑现有测试/fake-cli；核查 B01–B09，按阶段分派，B07/B08 后续内容不阻断 A。
- A02 统一资格、独立状态机骨架、模型配置来源及预检 opt-in、PID/cleanup、日志约束、稳定匿名槽。
- A03 ADR-001 单一事件真相源、业务/遥测分轨、catalog 注册/墓碑、伴生锁/幂等/崩溃恢复、SQLite 版本不符即重建的派生投影；旧 V1 只读适配，不做历史事件迁移。
- A04 单路 cancel/replay、SSE、最小 API、一次性 code 握手及安全投影。
- A05 Web 仅三页：任务与进度、匿名并排评审（文本/Diff）、极简历史。其余页面、解析器、全量配置编辑器、复杂统计暂缓。
- A06 Mac/Windows Document/Build 分开验收；无 Web CLI、浏览器关闭后任务继续、重开可恢复、不自动重发。
- Gate A：既有测试无退化；fake-cli 0/1/2/4 quorum、单路重跑、断线重连、路径/跨源/盲审负例；append 中断、尾损坏/断链、artifact 丢失、intent 未决、并发写/幂等、删除 SQLite 重建语义等价；legacy 只读；三页真实端到端、一次性 code 重放拒绝、服务实例会话跨授权页面及实例隔离；同时通过 R13–R15 的遥测压测、缓存重建、注册故障与跨平台伴生锁实测；每个宣称支持平台有实机证据。无当前阶段 P0/P1；其他阶段功能不得作为 A 验收阻断。

### Phase B-a / V2.0a：核心可用闭环

- BA01 冻结 Anchor/ManifestSummary/Claim/EvidenceRef/Check/Decision/Rubric Schema；worker-result 1.0 兼容，锚点消费协议与分页。
- BA02 轻量 MD/CSV/XLSX/文本 PDF、Git/Test 的 L1–L2，数值复算及反例；不引入 Docling/OCR 重型依赖。
- BA03 通用 HTTP API Adapter、受控只读 Evidence/Domain Judge + Rule Judge，Review 1+1；真实模型及 usage provenance、无 Shell/无静默 fallback。
- BA04 Document Winner/简单 Fusion（MD/JSON），盲态合成/验证/预览；Build Winner、Tier 1 post-run 独立验收及 Diff，未验收不称赢家；人工裁定采用最小结构化/CLI 操作，独立 DeliveryVersion。
- Gate B-a：错锚点/错页/错格/错金额、假引用、输入缺失、只读工具越权、API 错误及未知用量、Review 缺复核、操作员可见唯一执行者但裁判身份封存、多候选揭盲不回归、盲态合成、交付版本冲突、Build post-run 时序与清理负例通过；真实 Document Review 与 Build Winner 各至少一场，历史 Race 不退化；关键结论人工核对，不声称完整 L3–L4 或严格 held-out。无当前阶段 P0/P1。

### Phase B-b / V2.0b：深度质量与多格式交付

- BB01 DOCX 复杂结构、L3–L4、确定性预分桶与多对多 ClaimGroup；可选 Docling/OCR 经 PoC 才启用。
- BB02 Deep 共享基线、Top-K、有限质疑与修正、裁判团/仲裁、预算护栏、限流恢复。
- BB03 三栏评审、证据预览、人工改判/复验、DeliveryVersion 重生成；Word/Excel/PDF 导出（中文跨平台 PoC 后冻结渲染器）。
- BB04 Build Winner 的 plan/preview/approve/apply/verify；Tier 2 可选 PoC 与独立安全验收；代码 Fusion 实验性、不阻断发布。
- Gate B-b：唯一正确发现、多数错误、粒度拆分/汇总/歧义、反证、候选顺序、哈希篡改、提前 reveal、人工重生成、合成新错误、预算触顶/限流/未决状态、中文导出与未批准 Apply 负例；真实 Document/Build 至少各一场预算内 Deep E2E。Tier 1 仅 isolated_post_run；Tier 2 如发布则单独实机验证恶意越权/隐藏测试，否则未验证并阻断高风险任务。无当前阶段 P0/P1；不以可选严格模式/实验性代码 Fusion 阻断可信本地核心发布。

### Phase C / V2.5：策略与专业能力

- C01 完善已有 Review/Race/Debate，补 Direct/Team/Hybrid 与六策略统一 plan/执行协议；用 DAG 和失败传播测试。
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

任务依赖 A→B-a→B-b→C→D，V1.5 只冻结必要接口、预留 schema 扩展点，不预建全部后续实体；UI 每阶段纵向交付真实功能，不建设大而全的空壳。每阶段可单独发布、回滚，下一阶段必须经过独立审阅裁定，不将未完成内容标为已完成。

## 16. 独立验收与产品有效性

测试分层：纯函数/Schema 单测 → fake CLI/模拟 API 集成 → 安全与故障注入 → 真实 CLI → Mac/Windows 本机 Web E2E → 独立专业人工验收。任何通过记录注明 commit、平台、CLI/model 证据、输入 hash、命令、exit code、结果 hash、未验证项、费用覆盖。CI 绿灯不能代替真实 CLI；无法在当前平台实测则显式标记，不造结果。

| Gate | 关键反例/断言 |
|---|---|
| G01 配置/模型 | 未传 config 的加载顺序；无效 effort；requested≠observed；修复授权/备份/锁；未验证模型不得记为真实 |
| G02 运行 | 0/1/2/4 quorum、超时/取消/PID重用/残留、单路重跑、事件尾损坏与断链、删除索引重建、外部 intent 未决不重发、预算护栏 |
| G03 隔离/盲审 | symlink/junction/路径穿越、注入、泄漏、顺序、提前 reveal、hash；Tier1 只读工具及后置验收，Tier2 另测恶意越权和 oracle 泄漏 |
| G04 证据 | 错锚点/错页/错格/错行/错主体/错期/错金额/同名文件/公式缓存/缺失/反证，不得错误通过；大文件分页与覆盖限制 |
| G05 质疑/裁判 | 多数错误、少数正确、虚构证据、重大 veto、共享基线、拆分/汇总多对多、Top-K/调用预算、未决争议保留 |
| G06 交付 | 盲态合成、拒绝结论未复活、新命题重核验、人工改判新版本、旧审批失效、中文多格式一致、dirty/HEAD 改变拒绝、独立测试 |
| G07 Web | 三页 MVP、SSE重连、无伪进度、一次性 code 过期/重放、路径/Host/Origin/CSRF/XSS、匿名/揭盲、后续中文预览与人工留痕 |
| G08 评测 | Oracle Point ID 多对多及去重、指标分母、未知费用、模型身份、失败样本、按隔离档位检验 oracle 泄漏、dev/holdout、配对 trials、低样本告警 |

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

本规范为已通过产品方向的实施蓝图，不自动授权修改主工作区、安装软件、扩大权限、云端传输真实资料、采购模型、推送或部署开发结果。下一步仅由 ZCode 在新分支启动 Phase A，先复跑基线，依据二审补充 R13–R16 提交 A01–A06 详细 PR/依赖清单、PoC 设计、验收矩阵及三页范围预审，关闭阻断项后完成 ADR-001/002 最小 PoC；不得提前建设 B-a/B-b。可使用 Arena 自身进行只读方案赛马，但不能以 Agent 一致意见替代实测。

阶段退出必须生成：
- 变更及架构决策记录（ADR）；与本规范偏差及批准理由。
- 独立测试证据索引、真实验收报告、遗留问题与风险。
- 使用说明、配置迁移与回滚指引。
- 模块需求 M01–M10、缺陷 B01–B09、验收 G01–G08 及 Gate A/B-a/B-b/C/D 的追踪矩阵。

最终原则：优先交付可验证、可复核、可直接使用的结果；先让用户实际愿意长期使用，再讨论订阅商业设施。
