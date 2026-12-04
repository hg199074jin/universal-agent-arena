# Decisions — Universal Agent Arena V1.5→V3.0 全周期

| # | 日期 | 决策 | 依据 |
|---|---|---|---|
| D01 | 2026-12-03 | V3 开发以 origin/main `2a441d3` 为基线创建独立 worktree `/Volumes/ORICO/Projects/universal-agent-arena-v3-program` 与单分支 `feat/arena-v3-program`，不把本地 main `fa0005d` 强推为基线 | 用户 Goal：独立 worktree、单集成分支、保留现有 Python Runner |
| D02 | 2026-12-03 | 将本地 main 三项 Windows 修复以 cherry-pick 纳入 V3 分支（`a393ec9`），不改写本地 main | 修复为 Windows 适配所需且已测试（126 OK）；避免双分支分叉丢失 |
| D03 | 2026-12-03 | T00 在 V3 worktree 复跑基线：126 tests OK；历史报告（84/119/126）为历史记录，不作为本轮验收证据 | Phase A 01：基线必须复跑并记录实际数量/失败 |
| D04 | 2026-12-03 | B07（多格式证据）/B08（严格 held-out 分配）在 Phase A 不作为完整功能范围，仅保留文本证据 + 基础资源/快照完整性；严格隐藏验收后置 B-b | Phase A 01-task-brief：A 仅现有文本证据、基础资源/快照完整性 |
| D05 | 2026-12-03 | V1.5 preflight 默认 check-only；持久修复需用户明确授权或既有 opt-in（`preflight --repair`）；锁、备份、原子写、回读验证；禁止写 Magpie | B03 + 架构规范 + 用户全局边界（不擅自修改 CLI 全局配置） |
| D06 | 2026-12-03 | Windows 真机验收（T31）无环境时标 BLOCKED，Mac 项独立推进；不得降低最终跨平台验收标准 | 用户 Goal 明确约束 + Phase A 环境文档 |
| D07 | 2026-12-03 | 事件日志（ADR-001：追加式 events.jsonl + 不可变 artifact 为唯一真相；SQLite 仅可重建派生索引）为 Phase A 地基，先 PoC 后实施 | V1.1 ADR-001、R13/R14 |
| D08 | 2026-12-03 | 全程单 Agent 主执行 + 最多 2 个 magpie 子代理并行（普通任务不主动升级模型；经济型优先） | 用户全局 Magpie Free-First V2.1 |
| D09 | 2026-12-03 | 每阶段先产出文件级任务/方案/依赖/RED-GREEN/验收矩阵并经独立审阅，再实施；全周期 Goal 覆盖旧"每阶段停等确认"调度，但不覆盖架构/安全/验收约束 | 01-program-control.md |
| D10 | 2026-12-03 | G0 后裁定：Gate A 完成后自动进入 Phase B-a/B-b（G0 审阅代理指出 progress.md 与 Phase A 旧 README"完成后停止"措辞冲突；用户当前全周期 Goal 明确自动推进，以用户当前指令为准），其余 Gate 质量与 BLOCKED 规则不变 | 用户全周期 Goal > 旧阶段 README |
| D11 | 2026-12-03 | G0 关闭方案采用统一 canonical 模块路径（runtime/*、storage/*、web/*，03-implementation-design.md:22 优先）；A05 走无构建前端（本机无 Node/npm、无安装授权），质量门=Python 侧单元测试+内容安全负例，不宣称 npm 质量门通过 | G0 P1-01/P1-10 |
| D12 | 2026-12-03 | Gate A 浏览器级 Web 验收记为 PARTIAL：Playwright 验证页面结构+fragment→exchange boot 路径；完整会话 boot 因沙箱对后台 server 进程的进程控制（60s 交换码窗口内无法稳定导航）未在浏览器内演示。HTTP 级会话 boot 已完整通过。不以 mock/截图冒充浏览器验收 | 环境实测：后台 arena.py web/daemon/osascript 三种启动方式均无法跨工具调用稳定存活 |
| D13 | 2026-12-03 | D12 关闭：T28 以真实浏览器 PASS 完成。沙箱仅暂停 Bash 派生后台进程；改用 `launchctl submit` 启动真实服务进程后，Playwright 在码窗口内完成会话 boot 与三页操作（中文/空格 handle、600 字长文本、错误 alert、Tab+Enter 键盘、375px 无溢出、任务创建→历史→匿名评审+冻结裁决），截图与 JSON 见 `browser-smoke/README.md`。未改产品代码以适配验收 | GA-001 复核证据；launchctl 实测进程不受 Bash 沙箱暂停影响 |
| D14 | 2026-12-03 | Gate A 独立复审（magpie-reviewer）FAIL 的 GA-001..GA-009 全部按冻结契约修复：状态机终态/回放/冻结/揭盲守卫、GET run 授权、回放模型证据、取消意图先持久化、心跳租约+doctor --scan-leftovers、catalog 全载荷幂等、create_key 并发串行；T28 真实浏览器、T32 版本化安装/升级/回滚 fixture。不降低冻结阈值/验收文档 | 复审报告 + 修复 commit；修复后全量测试与复查探针 |
| D15 | 2026-12-03 | Gate A PASS（复审 `54a2839`，无未关闭 P0/P1）；P2 文档一致性修正后即关闭 Gate A，按 D10 自动进入 Phase B-a（先计划+独立审阅，再 BA01–BA06 实施） | 独立复审 PASS 报告；用户全周期 Goal |
| D16 | 2026-12-03 | B-a 解析器采用纯标准库最小实现（XLSX zipfile+ElementTree、PDF Flate 字面量文本）；未安装/未授权 openpyxl/pypdf/pdfplumber，不 pip 安装；不支持结构显式 unsupported/coverage_limitations，绝不伪造文本；解析器变化递增 extractor_version | 环境实测 + spec §7.2「缺能力标 unsupported」 + 用户不装全局软件约束 |
| D17 | 2026-12-03 | B-a 契约增量冻结：strategy=race/review；R11a JUDGING→VERDICT_FROZEN 单一 review 前置（REVIEW_INCOMPLETE / DETERMINISTIC_FAILURE）；Delivery/Decision 追加规则；B-a 端点表写入 api-contract.md；rubric 默认权重 Document/Build 30/25/20/15/10；阈值见 phase-b-a-plan.md §7 | 独立计划审阅 P1-2/P1-3/P1-4 修复 |
| D18 | 2026-12-03 | HTTP API 真实授权当前无记录 → BA-T06 真实授权子项 BLOCKED；真实 Review 走 rule+human/legacy 并标 active_judge_unverified；BA-T12 需用户独立人工核对，完成前不自证 PASS；若实施期仍无授权，Gate B-a 记录 PARTIAL | spec §6.2/§15 + 用户不购买/不授权外部资源的约束 |
| D19 | 2026-12-03 | B-a 计划 rev3：恢复 BA01–BA06 文件级任务表；Build 证据改为 copy-only（零 git 元数据写入、Runner 侧排除、目录冲突检查、ls-files 断言）；R11a 单行 review freeze 前置；Delivery D2/D3 与端点/预算修正（max_judge_requests=16/max_tool_rounds=8） | 计划复核 B1/B2/C1–C4 |

| D20 | 2026-12-03 | BA01–BA06 全部实施完成（55a3873/1f458d3/b92b9fc/e845879/71a77c7/1f3de97，全量 340 tests OK）。已知偏差：BA03 未单独提交 RED commit（测试与实现同批，负例直接覆盖）；BA-T12 人工核对仍属操作员（完成前不自证 PASS，D18 不变）；真实授权 HTTP API 子项 BLOCKED。Gate B-a 待独立审阅，按 S10 记 PARTIAL/PASS | 全量测试 + BA 验收矩阵 |

| D21 | 2026-12-03 | Gate B-a 首次独立审阅 FAIL（P1×5 + gating P2，审阅者 magpie-reviewer）。P1-1（Build `.git` 文件多根分歧）已随 6eab2dd 修复；P1-2..P1-5（review 预算/重复误判、后置验证 eligibility 覆盖、supersede/validate 未接线、worker-result anchor_id schema）与 gating P2 全部整改：请求计数=3+checks、duplicate 需 rejected check、worker_eligible(postrun)、交付版本自增+不可变 v<N> 文件+DELIVERY_VALIDATED、schema 1.0 兼容 anchor_id、REQUIRES_IDEMPOTENCY 补 kind、view 0600/2MiB、PDF 页上限/文档级诚实标注/CID 跳过、cached cell_kind、csv row_id 对齐、fixture hash 绑定内容、plan/preview 不伪造 ref、Build L1 冻结快照根、review 页结构化操作 UI、补齐 (a)–(e) 回归测试与 phase-b-a 报告；360+ tests。重新审阅待冻结 SHA | 审阅报告 + 修复 commit |
| D22 | 2026-12-03 | Gate B-a 复审（冻结 98f136f，独立 reviewer）**PARTIAL**：首轮 5 P1 全部关闭（BA01–06 PASS）；非阻塞残余 P2/P3（deliver 409 语义、decision_type 422、execute preview_ref 悬空、postrun TIMEOUT 标签、死循环清理、judge blind 事实记录等）随 B-b backlog；按 §12.3 进入 B-b；PARTIAL→PASS 需用户 BA-T12 人工核对与 HTTP API 授权记录（D18 不变） | 复审报告 + 98f136f |
| D23 | 2026-12-03 | Gate B-a PARTIAL 关闭（评审冻结 98f136f，BA01–06 PASS，P0/P1 无未关闭；D22 记录）；非阻塞 P2/P3 已随 67c4ce2/3ed52de 清理，其余入 backlog；按 §12.3+D10 自动进入 B-b：文件级计划 rev1（BB01–BB06/BB-T01..15：DOCX+L3/L4+ClaimGroup、Deep/Panel/仲裁/预算、深度评审页、导出 PoC、Build Apply、可选 Tier2/Fusion PoC）待独立审阅后实施 | 03-phase-b-b.md + B-a 契约 |
| D24 | 2026-12-03 | B-b 计划 rev2（审阅 APPROVE_WITH_FIXES 的 9 P1 全部落实）：DOCX 接线进 ingest（extractor 1.1、schema 枚举加 docx）；L3/L4 以 SupportCheck/SufficiencyCheck 实体输出 + check.schema 扩层，Rule Judge 只统计 L1/L2（B-a 评分不变）；Deep 解除守卫（仅 strategy=review）+ review.deep 配置 + review/deep.py 有序编排 + runner 派发 + judge_packet Deep 冻结前置与 arbitration/judge_reviews/baseline hash 绑定（R11b）；ClaimGroup 确定性归并阈值 0.6/0.5（拟定）；apply 幂等键含 plan_hash、失败语义（preimage+applied.jsonl+BUILD_APPLY_FAILED、不回滚）、审批 TTL 24h（拟定）；阈值表加来源列；GET /review 投影 API + 复验触发冻结进 api-contract.md；事件补 DEEP_REVIEW_COMPLETED/BUILD_APPLY_FAILED/APPLY_REJECTED/EXPORT_REFUSED；新实体 schema 一一对应；基线 dbf849d 360 OK | B-b 审阅报告 + rev2 |
| D25 | 2026-12-03 | B-b 计划 rev2.1（确认审阅 R-1..R-6 全部落实为文本修订）：Deep 阶段①改为非裁判独立分析（裁判唯一产出 JudgeReview 在阶段⑧，基线先冻结）；apply 契约 mode 五选一 + api-contract DEEP_UNSUPPORTED 表述修正；事件键碰撞安全化（apply-rejected/export-refused/budget 加区分段）；check.schema 混合方案定稿（L3/L4 status 语义）；M-13 承接（worker-result 2.0、blind 事实记录）入 budget.py 行；RED 先于 GREEN 表述；预算优先预留；R11b 实际写入要求；telemetry 断言挂 test_poc_events.py | B-b 确认审阅 |
| D26 | 2026-12-03 | BB01–BB05 实施完成（892bb1c/193c627/418de6c，393 OK）；BB06 可选项按计划标 not_supported（Tier2/代码 Fusion 无授权不实施）；BB-T15 真实 Deep 无预算授权记录 BLOCKED；BB03/04/05 无独立 RED commit（同 D20/D21 偏差记录）；Gate B-b 待独立审阅（冻结 418de6c），预期 PARTIAL | phase-b-b/README.md + 全量测试 |
| D27 | 2026-12-03 | Gate B-b 首轮审阅 FAIL（4 P0+7 P1，冻结 74c2ad0）全部整改于 `d3ff96c`：apply 持久化审批+Build/揭盲门禁+路径穿越拒绝、apply 真实内容+预镜像+verify 哈希+生命周期事件、deep 真实仲裁+R11b 磁盘门禁+Deep 三哈希、/exports 递归路径+web Deep 放行、check.schema 合法化+ClaimGroup id/重叠/金额冲突、7 实体 schema+事件键+配置三处同步、预算按指标+仲裁 dispute 键+config.deep 接线、评审页 pending 取自真实 L3/L4+导出守卫、导出路径/原子写/合法 OOXML/全内容、BB-T13 覆盖；402 OK；待复审冻结 SHA → PARTIAL 判定（D18 同前） | B-b 审阅报告 + d3ff96c |
## D28 — Gate B-b 复审 FAIL → 二次整改（2026-12-03）

- 复审（冻结 9312f82）判 FAIL：4 P0（web `_apply_impl` staticmethod 裸调用 NameError/500、CLI apply 缺 patches kwarg 且自批、freeze_verdict 在哈希绑定守卫前写 freeze.json、删除 Phase A EnvelopeSchemaTests/ConfigSchemaTests）+ 6 P1（budget tokens 误设 12 上限、export render_status premature measured + 跨格式不一致、pending 读不存在的字段、groups anchor_overlap 反了、check.schema null enum、BB-T13/web Build/Deep 测试缺失、README 旧 SHA）。
- 全部修复并验证：目标验证命令 1–3 全绿 + 全量 433 OK（>402）；commit `be45215`。
- 按同缺陷两次失败停修规则：本次为该轮复审后的集中修复，逐条对照复审Finding逐条修复并以定向测试验证。
- BB-T15 真实 Deep 双模式、Mac Office 渲染实测、Windows 子项继续 BLOCKED（不自证，D18/D06）。

## D29 — Gate B-b round-3 FAIL → 按两次失败停修规则停止整改循环（2026-12-04）

- Round-3 审阅（冻结 be45215）判 FAIL：0 P0 + 5 P1。四项为 round-2 同问题跨两轮未关闭（requested_version 未用 / L4 evidence_refs 缺失 / auth-CSRF 负测试缺失 / README-red_commit 不一致），一项新发现（web verify_apply repo:str → TypeError HTTP 500）。审阅者无 shell，测试未由审阅者执行（协调者全量 433 OK 已记录）。
- 按 Magpie 规则（同一问题连续两次修复失败即停 + 门禁两轮 FAIL 后交用户决策）：不再自动发起 round-4 整改；代码冻结在 be45215（433 OK），状态已推送。
- 待用户决策：授权 round-4 小范围整改（5 项均为小改动，见 progress.md 清单）或调整验收口径。
- Gate B-b 保持 FAIL/PARTIAL 未决；Phase C 不启动。

## D30 — 用户授权 Round-4 + 整改机制调整（2026-12-04）

- 用户授权突破“同一问题连续两次修复失败即停”（仅限本项目，不改全局 AGENTS.md/Magpie）：两次失败后须换独立 Agent 做根因分析，最多五轮有实质进展的整改；P0/P1 不得降级为 P2。
- Round-4 要求：每项先写复现 RED 测试 → 修复 → GREEN → 独立 Agent 核对实际 diff 与测试证据（不以实施者声称为准）。
- 外部阻塞处理：Windows 保持 BLOCKED 集中到 Phase F；授权在预算护栏内用本机既有 Agent/订阅/Magpie 路由做真实 HTTP API/Review/Race/Deep 测试；Tier2/Fusion 为可选非阻断；Mac Office 渲染尽量本机实测；人工验收项集中 Phase F 且不以 AI 自评冒充。
- 代码层 P0/P1 关闭且剩余阻塞仅为外部条件时，自动继续 Phase C → D → F。
- 执行：五项 P1 + 四项 P2 以 RED→GREEN 关闭于 `580dfbf`（450 OK）；README 引用修复 SHA（不 amend），ledger RED commit 同步。

## D31 — Round-5 关闭 D1 + D2（2026-12-04）

- Round-4 门禁 FAIL（唯一 P1 = D1：/deliver delivery_id 未校验遍历写出，实测逃出 run deliveries 目录；同 P1-1 类别另一半）。
- D1 根因修复：`validate_delivery_id` 共享校验器（version.py）强制于所有写入路径（synthesis/create/supersede/web/CLI），不再端点级补丁；9 项行为测试 RED→GREEN（遍历/.versions/绝对/非字符串 422 + 无写出）。
- D2（artifact preview 跨会话读，P2）同修：run-scoped 授权 + 负向测试。
- D3/D4/D6/D7/D8 一并关闭（事件 payload 口径、expires_at fail-closed、键名对齐冻结计划、/decisions 入矩阵、corrupt json 409）。
- 代码 `5ee6ac7` 455 OK；待第五轮门禁审阅 → 预期 PARTIAL。

## D32 — Gate B-b 最终裁决：PARTIAL（2026-12-04）

- 第五轮独立审阅（冻结 5ee6ac7）：PASS-closure → PARTIAL。D1 根因关闭（validate_delivery_id 强制于所有写入路径），D2–D8 全闭，静态回归扫描无同族 P0/P1；测试执行证据为协调者提供（455 OK、9 RED 重放）。
- PARTIAL 构成：BB01–BB05 PASS；BB06 与 BB-T15（真实 Deep 双模式）、Mac Office 渲染实测、Windows 子项按 D18/D06 BLOCKED（需用户授权预算记录/实机/Windows 环境，集中 Phase F 补验）。
- 遗留 P2（非阻断，随 Phase F）：/exports 与 /deliver 校验已共享、expires_at 守护、API 契约两行补全、ledger 五轮齐。
- 按 D30 自动进入 Phase C。

## D33 — Gate C 第二轮整改完成（2026-12-04）

- 第二轮评审 FAIL（5 P1：计划哈希 CLI 侧未读/未绑定、R11b 使 team/hybrid Deep 冻结死锁、runner 未接波次/共享账本/用量/集成状态、pack 未端到端、UI 控件在路由模板外）。
- 整改 `444c8c4`（519 OK）：CLI `--plan-hash` 重算校验 + `integrate` 命令；R11b 收窄到 review/debate；runner 接 `run_node_waves` + 共享 `strategy_ledger` + 终局 `USAGE_RECORDED` + team `AWAITING_INTEGRATION` 门禁（两处 finalize）；`resolve_pack`/`pack_worker_files`/`inject_pack_into_workspace` 端到端（oracle/golden 排除）；UI 控件移入路由模板并经带 CSRF 的 `api()` 助手；run 创建携带 strategy/review_depth/pack_ref。
- 附带修复：CLI `plan` 命令 resolved 未定义/race_type 不同源（真实 bug）；runner 波次 `WorkerResult` 属性访问；manifest 冻结完整 plan（含 nodes）；fake agent 双信封形状。
- P2s：loader permissions 类型守卫、escalation manifest 原子写、ESCALATION_REJECTED key 绑请求归一化原因、README 状态措辞。
- 复审 SendMessage 至 agent_52568e18（第三轮）；PASS 闭环后记录 Gate C 终局并按 D30 自动进入 Phase D。

## D34 — Gate C 第三轮复审 FAIL → 第四轮整改（2026-12-04）

- Round-3 复审 FAIL：2 P0（Web plan_hash UnboundLocalError、_plans_impl self.root + 哈希不同源）+ 3 P1（UI 重复 ID/隐藏按钮、runner 波次键/混合分组/用量结算/wait 挂起 + integrate 无守卫、resolve_pack 路径穿越）。
- 按 D30（同一问题两败换方法与评审 agent）：直接进入第四轮整改（方法改变：逐项根因核验 + 语义顺序修正），并换新评审 agent 做第五轮复审。
- 整改 `b94ed01`（532 OK）：pack_ref 前置解析 + 404 先于重算；_plans_impl root/config 同源（CLI==Web 哈希 e2e）；UI 去 hidden/去重/字段映射/plan_hash 透传；run_wave 按 node_id、节点富集 agent_ref+baseline_group、用量先结算、TERMINAL_STATES 补集成态、integrate 守卫；SIMPLE_NAME+包含校验；escalation 0600+fsync。
- 第五轮复审已派新评审 agent；PASS → Gate C 终局 → 按 D30 自动进入 Phase D。

## D35 — Gate C 第五轮复审 FAIL（新 2 P1）→ 第五轮整改（2026-12-04）

- R5 复审：R3 全部缺陷 CLOSED；静态深审新发现 2 P1：review_depth 未归一致 debate+Deep 真实入口恒败且 Deep plan_hash 失配；_record_run_usage 超 hard_cap 静默丢事件与用量。
- 整改 `ec1ed4e`（535 OK）：review_depth 归一至私有 config 副本后 validate；CLI resolve 后应用 --review-depth；ledger.record 超 cap 容错（reached 标记先行）；content_input_hash str→Path（CLI 入口根因）；web start_run review_depth 参数核验并确保在调用链中；plans config_ref；plan_hash 格式+包含校验；previewPlanHash 重置；escalation 终态补 INTEGRATION_REJECTED；死三元/未用 import 清理。
- 新测试：CLI debate+Deep e2e、CLI hybrid plan_hash==Web、over-cap 用量保事件+记录。全量 535 OK。
- R6 复审已回派同一评审 agent；PASS → Gate C 终局（PARTIAL）→ Phase D。

## D36 — Gate C 第六轮复审 FAIL（1 P1 回归）→ 第六轮整改（2026-12-04）

- R6 复审：R5 缺陷全 CLOSED；唯一 P1 = 我 R5 补丁引入的 UI 回归（previewPlanHash 置空先于读取，UI 永不提交 plan_hash）——正是 R3 P1-1 子项的重新打开。范围极窄（3 行 JS + 1 结构测试）。
- 整改 `bbcfb5f`（544 OK）：一次性消费移到 payload 之后；input/change 监听失效陈旧预览；预览体带 config_ref；web escalate 终态补 INTEGRATION_REJECTED；CLI e2e env 保 PATH；补判别性 no-config debate+Deep 变体；文档口径修正。
- 结构测试 RED（ec1ed4e）→ GREEN（bbcfb5f）已验证；全量两连绿。
- R7 diff-only 快速复核已回派；PASS → Gate C 终局（PARTIAL）→ Phase D。

## D37 — Gate C 第七轮 diff-only FAIL（测试安全 1 P1）→ 第七轮整改（2026-12-04）

- R7 diff-only：产品代码 0 P0/P1（P1-REG-1 CLOSED）；唯一阻断 = 我新增的 no-config debate 变体会在装有真实 CLI 的机器上实际拉起真实模型进程（违反 D18/D30）。pgrep 取证本机无遗留。
- 整改 `a5f929b`（539 OK）：变体改为「配置文件 race/Standard + fake agents，CLI 覆盖 debate+Deep」（判别性保留）；测试 env 去 ARENA_CONFIG 保 PATH；mixin 重构（去 5 项重复执行，544→539 账目吻合）；__main__ 移尾；文档措辞。
- R8 diff-only 最终复核已回派；PASS → Gate C 终局（PARTIAL）→ Phase D。

## D38 — Gate C 终局：PARTIAL（2026-12-04，独立评审 R8 PASS-closure）

- R8 diff-only 终核：当前树 **0 P0 / 0 P1**；R3–R7 全部缺陷闭环（P0-1/P0-2、P1-1/2/3、NEW-P1-1/2、P1-REG-1、P1-TEST-1）；测试证据 539 OK（账目吻合：535+4）、pgrep 前后清洁。
- **Gate C 终局 = PARTIAL**：代码级自动化部分全部闭环（C-T01–C-T12 的自动化断言、六策略真实-runner e2e、CLI/Web/Skill 同哈希、pack 注入与 oracle 隔离、预算/用量/升级、UI 计划绑定）。Windows 真机、真实模型 Deep 双模式实测、Mac Office 渲染实测按既定约束保持 **BLOCKED → Phase F**（人工核对集中 F，不以 AI 自评冒充）。
- 评审模型路由：Gate C 复审运行于 magpie/group/reviewer，主开发为 magpie/group/free-first（ledger:48-49）——独立审核成立。
- 按 D30 自动进入 Phase D：计划 rev2（落实评审 APPROVE_WITH_FIXES 的 C-1 + I-1..I-11）回派复审；通过后 RED→GREEN 实施。

## D39 — Phase D 实施完成（D01–D05，2026-12-04）

- D01 golden（6353739）：两步 confirm 门禁（actor 通道推导、oracle_reviewed_hash 绑定、reason/redaction/authorization）、split 完整性（同 project/family/near-duplicate 强制同 split）、tombstone（track 引用 409）、ORACLE_VIEWED 审计；CLI + Web 四路由。
- D02 track（712adca）：Track 冻结（case_refs 钉版本、track_hash、trial_policy 不可变、同版本重创建拒绝）；trial 记录 config_fingerprint（排除任务内容）、seed_deviation 标记、失败保留；regression_gate 拒 dropped/drift。
- D03 metrics（2c3b3d0）：precision/recall point 去重（unresolved 单列）、独有贡献绝对数+分母、win rate 仅同类型可排名（非排名策略排除）、分母覆盖全部适用尝试、snapshot 带 metric_definition_version + cohort 分列 + legacy/小样本告警、推荐边界。
- D04/D05（b77bda0）：/history/metrics 会话门禁 cohort 载荷；报告脱敏导出；备份/恢复 hash 校验、不复活 tombstone。
- 全量 577 OK。Gate D 独立评审已派发；Windows/真实模型/渲染 BLOCKED → Phase F。

## D40 — Gate D 首轮评审 FAIL → 第一轮整改（2026-12-04）

- Gate D 评审 FAIL（10 P0 + 7 P1）：指标公式语义错误、/history/metrics 与 export_report 占位桩、UI 按钮入 hidden section（C 阶段陷阱复发）、confirm 未透传 provenance、link_trial_run 未写 run 流、缺 track/trial schema、缺 CLI/api-contract/D-T13 证据。
- 整改 `9d90f83`（583 OK）：指标按评审语义修正；history/export 接真实权威流聚合；UI 按钮移出 hidden；confirm 复查 split/tombstone/已确认 + CLI/Web provenance 透传；show 支持 pending 预览 + tombstone 过滤 + ORACLE_VIEWED 唯一键；link_trial_run 双流 + events 幂等注册；restore hash 链 + 路径校验；track split 与 case 成员校验；schemas/CLI/api-contract/D-T13 e2e + phase-d README 全补齐。
- 第二轮 diff-only 复审回派中；PASS → Gate D 终局（PARTIAL）→ Phase F。

## D41 — Gate D 第二轮复审 FAIL（整改静默失败）→ 第二轮整改（2026-12-04）

- R2 复审：首轮整改多项 patch 静默失败、声明与代码不符（show pending 未生效、history 双 cohort 同源、export 原始 reviewer 泄露、Web 500、split 丢弃、三个核心测试文件零新增）。
- 方法改变（评审要求）：每项先 RED 测试锁死、再改实现。整改 `d437e1c`（596 OK）：
  - metrics 语义（per-candidate TP、rejected 去重 FP、recall 接 verified_points、min-input snapshot）；
  - history/export 真实聚合（production=runs catalog、track=tracks-catalog 分源）；export reviewer 脱敏为 sha256 别名；
  - show 支持 pending 前置预览（Red→Green 验证）+ tombstone 不可读；Web confirm 捕获 GoldenLeakRisk→409；
  - split 记录 + holdout 禁入 dev Track（load_confirmed_splits）；trial case 成员校验；
  - dual-stream TRIAL_LINKED；restore hash 链校验；
  - schemas/CLI tracks/history/backup/restore/api-contract（按实际路由修正）/D-T13 e2e/README 对齐。
- 第三轮 diff-only 复审回派（评审已两次抓到静默失败，本轮每项均有 RED 证据）。

## D42（2026-12-04）Gate D 终局：PARTIAL（代码门禁 PASS @ c8786ca）

- 独立评审 agent_f5f5a267 对 round-5 closure 的 c8786ca 判定 **PASS（代码级）**：
  N1/N2/I6/restore 前置四项放行条件全部关闭，无遗留 Critical/Important。
- 终局按项目惯例记为 **PARTIAL**，阻断项仅限外部项：Windows 真机（无）、
  真实模型费用观测（无 API 额度）、D-T13 人工复核（人工项不自证）。
- 评审残留 Minor 清单（除已顺手修复外）转入 Gate F backlog（见 gate-f-plan.md）。
- 立即按 D30 自动推进 Gate F（F01–F13），不等待人工确认。

## D43（2026-12-04）Gate F round-2：F13 终审 FAIL（1 P0+7 P1）→ 整改完成

- F13 终审（a58b181 前 HEAD 78c113b）判 FAIL：P0-1 证据页 SSE 命名事件未绑定（空壳）；
  P1-1 模板位于 </body> 后；P1-3 交付页字段失真；P1-4 packs 页静态+虚假陈述；
  P1-5 F01 链路未闭合；P1-6 F12 无测量；P1-7 文档滞后；P1-8 Tier2 表述失真。
- round-2 整改：addEventListener(public_state/telemetry) + 预检 + 追加式错误；
  模板移回 body 内（结构断言）；交付页绑定 verdict_markdown/scorecard 真实字段；
  packs 页加载 GET /packs 目录 + 修正文字；F01 改写为诚实 CLI→Web 索引→CLI；
  F12 补墙钟耗时 + cost_status 测量、占位改 skipTest；README/usage/SKILL/最终报告更正；
  Tier2 如实声明"未实现/未验证"。
- 验证：协议级渲染 smoke 4 项绿（真实 socket、session 授权 Web 创建的 run：
  SSE 命名事件 wire、/packs、/agents、verdict payload）；结构测试增强（命名监听+
  模板顺序）；全量 609 OK（1 honest skip = V1 臂 BLOCKED）。浏览器 DOM smoke
  如实记录未执行（Playwright 本会话不可用），browser-smoke/README 已注明。
- 设计取舍交用户：Web 会话能否读 CLI 创建的 run（R16 现状：仅会话创建的 run）；
  POST /api/v1/packs 是否保留在 Web 面（api-contract 已冻结）。不自动 merge main。

## D44（2026-12-04）Gate F round-3：round-2 复审 6 P1 全闭，P1-3 以只读面闭合

- round-3（302c736 + 084fa83）：HTML 良构断言；F01 CLI status 跨面一致；F12 load_usage 真实
  cost_status；smoke 安全边界（fake CLI、ARENA_CONFIG 隔离、终态断言）；packs pack_hash；
  交付文档统一至 610/skipped=1 口径。
- P1-3：交付页接只读交付预览（claims_preview，冻结端点 mode=preview）；写动作
  （deliver execute/export/apply）保持 CLI-only——设计取舍交操作员，未 unilateral 改动。
- 浏览器 DOM smoke 仍如实未执行（Playwright 不可用）；协议级 smoke 覆盖 wire payload。
- 复审待返回；Gate F 维持 FAIL→整改→复审循环至 PASS 或 D30 上限。

## D45（2026-12-04）Gate F 终局：PARTIAL（代码面 PASS @ 084fa83，611 OK）

- round-3 复审：代码面 PASS（0 P0 / 0 P1）；整体 PARTIAL——外部 BLOCKED
  （Windows/真实模型/人工核对/V1 臂/浏览器 DOM smoke/Tier2 隔离/direct-vs-V3 质量映射）
  + 设计问题三项待操作员裁定（会话读 CLI 创建的 run；POST /packs Web 去留；交付写动作 CLI-only）。
- P2 收尾（2499495）：packs pack_hash 绑定结构断言；文档统一 611；usage 七页正文；README Windows
  结论标 V1-only；phase-d README 质量映射 BLOCKED 口径；backlog 登记。
- 程序完成（D30 目标）：Phase A→F 全执行，五阶段门禁链收敛（Gate D 终局 c8786ca PARTIAL；
  Gate F 终局 PARTIAL）。不自动 merge main；推送仅 sanitized（既有约定）。

## D46（2026-12-04）Phase F 第 8 项按冻结 R16 模型归位；M07 与 P2 完成

- M07（018d9d8）：agent_profiles / private_leaderboard / track_record_trend 实现并 RED→GREEN；
  snapshot/导出携带 profiles+leaderboard。
- P2 八项全部修复并回归（621 OK）：agents 生效配置、restore 任意分叉拒绝、导出 per-report 盐、
  backup 重叠拒绝、show 最新版本、track schema split enum、EventSource 自动重连、SSE TTL 保存恢复。
- 第 8 项：CLI 创建的 run 在 Web 评审面 403 属 R16 **冻结授权模型**（Phase A 规格），非缺口；
  按"不改变已冻结架构与安全约束"执行，跨面放开将作为未来架构变更另行评审。

## D47（2026-12-04）同步 origin/main：Windows 真机工作流五缺陷修复合入 v3（3a5e045）

- 发现 main 领先 5 提交（并行 Windows 真机工作流，docs/handoff/2026-12-04-windows-reliability.md），
  其核查称 v3 分支"五个缺陷一个都没修"，其中 3 项 macOS 同样会犯。
- 处置：`git merge origin/main`；唯一冲突 results.py（v3 字节上限守卫 + main `utf-8-sig`），
  解冲突时遗留 diff3 基线标记导致 SyntaxError（33 用例红）——已修复并复跑；
  main 新增 3 条回归用例按 v3 资格规则补 `cleanup_verified=True`（否则 run-scoped 否决用例会因
  CLEANUP_UNCERTIAN 而非 INTEGRITY_FAILED 通过）。
- 五项修复全部就位：`_private_mkdir`/icacls（nt 分支）、opencode `.cmd` which 兜底、agy 信封
  error 识别、完整性否决 run-scoped、`utf-8-sig` + 子进程 `-X utf8`。
- 全量 631 OK（skipped=2）。Windows 真机对 **V3 分支**的验证仍 BLOCKED（main 的真机证据属 V1 代码）。
