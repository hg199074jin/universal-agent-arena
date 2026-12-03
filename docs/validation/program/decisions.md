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
