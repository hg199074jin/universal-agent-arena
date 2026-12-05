# Gate Matrix — Universal Agent Arena V1.5→V3.0

| Gate | 内容 | 进入条件 | 通过标准 | 状态 |
|---|---|---|---|---|
| A01.1 | 基线 | origin/main 冻结 commit；独立 worktree + 单分支 | T00 记录真实数量/失败 | DONE（126 OK） |
| A01.2 | RED 核查 + 细化计划 1 | A01.1 通过 | B01–B09 逐项 RED 复现或证伪；产出 traceability.md、preflight.md、T01–T32 文件级任务 | DONE（8/8 RED 复现；B07/B08b/B08-held-out 正确延期） |
| A01.3 (G0) | 独立预审 | A01.2 完成 | Architect/Security/QA 独立审阅；P0/P1 全部裁定关闭或改写方案；无未决方案问题 | CLOSED（APPROVE_WITH_FIXES，10×P1 逐条关闭：g0-closure.md + plan-task-details.md + state-machines.md + api-contract.md） |
| G1 | 最小 PoC | G0 通过 | P01–P04 通过独立复核；架构地基（锁/hash/read boundary、集成方式）验证 | PASS（CR-001–012 + V01–V04 全部整改：d25b10c 172 OK → 1f5d8e6 179 OK；最终独立复核 PASS） |
| Gate A (A06) | Phase A 验收 | A02–A06 完成 | T00–T32 全绿或合法 BLOCKED（T09/T14 拆 Mac/Win，Windows 子项无环境 BLOCKED 不阻塞其余项；T31 同）；clean install/rollback 通过；独立审阅无未关闭 P0/P1 | **PASS**（独立复审 2026-12-03：GA-001..GA-009 全部关闭，无未关闭 P0/P1；commit 54a2839；全量 262 OK/124.9s；仅 3 项 P2 文档一致性问题，已修正） |
| B-a / B-b | Review 1+1、HTTP Adapter、锚点、MD/CSV/XLSX/文本 PDF/Git/Test L1–L2、Evidence/Domain Judge、MD/JSON 交付、Winner/Fusion、Build 后验证；DOCX/L3–L4/ClaimGroup/Deep/panel/arbitration/预算/人工复核/导出/Build Apply | Gate A 通过 | 各阶段按 docs/implementation/full-program/02、03 验收矩阵；B-a 在 HTTP API 未授权时记 PARTIAL（D18） | **Gate B-a PARTIAL（重新审阅冻结 SHA 98f136f：magpie-reviewer/独立模型，360 OK 协调者运行）**——首轮 P1×5 全部关闭验证：BA01–BA06 全部 PASS，P0/P1 无未关闭；复审残余仅非阻塞 P2/P3（已入 backlog，随 B-b 处理）。按 §10：BA-T06 真实授权 HTTP API BLOCKED（D18）、BA-T12 操作员人工核对未完成、Windows BLOCKED（D06）→ PARTIAL；§12.3 按 D10 进入 B-b，残余清单入 backlog；PARTIAL→PASS 需用户 BA-T12 人工核对 + HTTP API 授权记录；**Gate B-b 复审 round-2 FAIL（4 P0+6 P1）→ 二次整改 `be45215` 433 OK → 第三轮独立审阅 **FAIL**（0 P0 + 5 P1，4 项跨两轮未关闭：requested_version 未用 / L4 evidence_refs 缺失 / auth-CSRF 负测试缺失 / README-ledger 不一致；新发现 verify_apply repo:str TypeError）。按两次失败停修规则暂停 → 用户授权 Round-4（D30）→ 五项 P1 RED→GREEN 于 `580dfbf` → Round-4 审阅新发现 D1（/deliver 遍历 P1）→ Round-5（D31）共享校验器根因修复 `5ee6ac7` 455 OK → **第五轮审阅 PASS-closure → Gate B-b 最终 PARTIAL（0 P0/0 P1；BB-T15 真实 Deep、Mac 渲染实测、Windows 按 D18/D06 BLOCKED，进入 Phase F 补验）** |
| C | 六策略/DAG/Task Pack/预算/Agent 管理 | B-b 通过 | 按 04-phase-c.md | R1 FAIL（3 P0+6 P1）→ d236db3；R2 FAIL（5 P1：计划哈希 CLI 侧、R11b 死锁、runner 接线、pack e2e、UI 模板）→ R2 整改 444c8c4（519 OK）；R3 FAIL（2 P0+3 P1）→ R4 整改 b94ed01（532 OK）；R5 复审确认 R3 全闭、新 2 P1 → R5 整改 ec1ed4e（535 OK）；R6 复审仅 1 P1 回归 → **终局 PARTIAL**（R8 PASS-closure @ a5f929b，539 OK）：代码级闭环（C-T01–C-T12 自动化、六策略 e2e、CLI/Web 同哈希、pack 隔离、预算/用量/升级、UI 计划绑定）；R3–R7 修复链 d236db3→b94ed01→ec1ed4e→bbcfb5f→a5f929b；真实模型/Windows/渲染 BLOCKED → Phase F |
| D | 黄金集/Oracle Point ID/Track/试验/指标/排行/建议 | C 通过 | 按 05-phase-d.md | R1 FAIL（10 P0+7 P1）→ 9d90f83；R2 FAIL（静默补丁轮）→ d437e1c；R3/R4 → 45f68ea；R5 PARTIAL（四项小改动）→ 2f47024；closure（c8786ca）N1/N2/I6/restore 前置全闭 → **终局 PARTIAL（代码门禁 PASS @ c8786ca，magpie-reviewer/独立模型）**：D01–D05 实现、六策略之外的黄金集两步门禁（actor 通道推导）、split 完整性、Track 冻结、trial 成员/seed 偏离/失败保留、cohort 去重指标（recall≤1）、导出脱敏、restore fail-closed；真实模型/Windows/D-T13 人工复核 BLOCKED → Phase F |
| F | 集成/回归/安全/恢复/真实产品对比/终审 | D 通过 | 全模块 M01–M10、B01–09、R01–16 traceability；必选 P0/P1=0 | round-1 FAIL（1 P0+7 P1：SSE 命名事件未绑定、模板越 body、交付字段失真、packs 静态壳、F01 未闭合、F12 无测量、文档滞后、Tier2 失真）→ a58b181；round-2 FAIL（6 P1）→ round-3 整改 → **终局 PARTIAL（round-3 复审：代码面 PASS 0 P0/0 P1 @ 084fa83；611 OK skipped=1）**：外部 BLOCKED（Windows/真实模型/人工/V1 臂/DOM smoke）+ 设计问题三项交操作员；不自动 merge main |

## 不可降级项

- T31（Windows 真机）：无 Windows 环境 → BLOCKED，其他 Gate 不因此放行 Windows 项。
- T09/T14 各自拆为 Mac/Win 子项：Windows 子项无环境 → BLOCKED（禁止 mock/Linux 冒充），Mac 子项必须真进程验证。
- 禁止为通过验收而修改真值、降级 P0/P1、伪造结果。
- Gate A 前不得实施功能代码（PoC 除外）；G0 已关闭，G1 为 PoC 硬门。


## Phase R follow-up Gate R（2026-12-05）

旧 `5b570b7` 自报 CODE PASS 被外部复审 `b70b215` 重新打开。按
`docs/implementation/phase-r-followup/` 09–12 完成 V0–V11 后，最终代码 SHA
`5708fa4395b9923dda2a41269a2a5ed1f57a3022` 的全量结果为 1002 tests / 0 fail /
1 skip（Windows ACL），compileall/node --check/git diff --check 通过；S26/S27/
浏览器有实际业务产物。独立终审结论以
`docs/validation/phase-r-followup/review.md` 为准：Round 3 已在 `5708fa4` 记
**PASS（0 P0/P1）**，故 Gate R **CODE PASS（内部工程标准）**；真实模型/Windows/
人工项未执行，Gate F 仍 PARTIAL，整体不得写 FULL PASS。
