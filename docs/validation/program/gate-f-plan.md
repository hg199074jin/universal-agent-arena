# Gate F / 最终集成集中修复 — 文件级实施计划（rev1）

分支 `feat/arena-v3-program`。前置：Gate D 终局 SHA 已登记（c8786ca，597 OK独立评审 PASS）。依据 `docs/implementation/full-program/06-final-integration.md`（F01–F13）。Gate F 是总验收——不替代各阶段门禁；剩余 P0/P1 不得延期到本阶段。

## 0. 纪律

- 先冻结全周期已完成版本（基线链 a6ba142→2a441d3→Gate A 54a2839→Gate B-b d3ff96c→Gate C a5f929b→Gate D d437e1c），导出 backlog，按 P0/P1/P2 分级；P0/P1=0 才可进入。
- 每项修复 RED/GREEN/变更证据；改底层契约必须重跑所有依赖阶段。
- Windows BLOCKED（真机无）如实报告，不冒充；Mac 实测范围如实记录。

## 1. F01–F06 阶段回归（真实闭环核验）

- F01 CLI/Skill/Web 新建→执行→裁决→交付→历史：同一 Core、权威日志、无重复 Runner（既有套件 596 OK + 补充 e2e：CLI start→wait→review 页面→history 一行链路断言）。
- F02 A 全量 T00–T32、R13–16：原门禁实际核验（tests/unit/test_gate_a_fixes.py 等既有）；跨平台缺失 BLOCKED。
- F03–F06：BA/BB/CC/D 既有套件全量回归（596 项）+ 各阶段验收报告补齐（docs/validation/phase-{b-a,b-b,c,d}/README.md 已有过程记录；Gate F 需汇总各阶段 commit 与测试数）。

## 2. F07 真实故障注入

- 既有 PoC：tests/unit/runtime/test_poc_events.py（事件链）、test_poc_telemetry.py（遥测丢失）、storage PoC（注册中断）、doctor --recover-run（崩溃恢复）。补：索引损坏（projection rebuild 幂等断言）+ 并发写（catalog 全局锁已有测试）确认在 D 后仍绿。

## 3. F08 安全独立复核

- tests/security 全部（web auth/CSRF/Origin、BB 负例、D 契约、pack 隔离 oracle 泄漏负例）；Tier1/Tier2 状态明确。

## 4. F09 Mac/Windows 支持矩阵

- Mac：完整流程实测（fake CLI + 真实 CLI 若环境可用）；Windows 真机无 → **BLOCKED**（F09 Windows 条件不宣称通过；Gate F 预期 PARTIAL 指向 Windows BLOCKED）。

## 5. F10 七页最终 UI

- 当前三页 + 指标面板（已加）；#evidence/#delivery/#agents/#packs 四页属 Phase F F10（rev2.1 计划决策）。
- 文件级：index.html 四 template + app.js 路由 + test_web_pages.py 结构断言（每页有内容标记：非 loading-only）。

## 6. F11 安装/升级/回滚

- tests/e2e/test_install_rollback.py 既有 + 版本锁定（pyproject/version.py）+ 权威日志兼容（旧 V1 read-only 已有）。

## 7. F12 产品有效性对照

- tests/e2e/test_phase_d_acceptance.py（direct vs V3 配对）扩为三臂：direct/V3 已有；V1 臂 BLOCKED（基线 worktree 无环境）；报告固定用例质量/耗时/费用观测 + 人工复核 BLOCKED 声明。

## 8. F13 全量独立代码/测试/证据审阅

- 派发独立评审 agent（模型隔离）：全模块 M01–M10/B01–09/R01–16/阶段测试 traceability；当前 P0/P1=0，P2 修复或遗留理由。

## 9. 交付

- docs/validation/program/{progress,task-ledger,gate-matrix,decisions,backlog,evidence-index,final-report,release}.md；final-report 汇总五阶段 commit 链、测试数、BLOCKED 清单（Windows/真实模型/渲染）、P2 遗留。
- README/usage 更新为实际功能（含 Review/Race/Deep/Team CLI 命令、Web 工作台、恢复/导出/评测）。
- Gate F 预期 **PARTIAL**（Windows BLOCKED；或 Mac 独立链路全过但 Windows 无实机——报告 Mac 实测范围）。不自动 merge main。
