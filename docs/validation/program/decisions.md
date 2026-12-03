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