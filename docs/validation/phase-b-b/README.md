# Phase B-b 验收与门禁记录（V2.0b，2026-12-03）

分支 `feat/arena-v3-program`。计划：`docs/validation/program/phase-b-b-plan.md`（rev2.1）。
基线：`dbf849d` 360 OK → BB01 后 372 → BB02 后 382 → BB03/04/05 后 **393 OK** → Gate B-b 审阅 FAIL（4 P0+7 P1）→ 整改 `d3ff96c` 402 OK → 复审 **FAIL**（4 P0+6 P1，含 self. 缺失 NameError、CLI TypeError、冻结前写 freeze.json、删除 Phase A 测试等）→ 二次整改 **`ba06879` 433 OK**（协调者运行）。

## BB01–BB05 实施

| BB | commit | 结果 |
|---|---|---|
| BB01 DOCX+L3/L4+ClaimGroup | 892bb1c | 12 tests；docx 解析器诚实 unsupported；推断不冒充事实；确定性归并 |
| BB02 Deep/Panel/Arbitration/Budget | 193c627 | budget caps/单一基线/阶段序/版本化仲裁；R11b 写入 state-machines |
| BB03 深度评审页/投影 API | 418de6c | /review 投影 + exports + apply 五模式；权限继承 A |
| BB04 导出 PoC | 418de6c | 同源 Word/Excel/PDF 一致；公式注入/覆盖拒绝 |
| BB05 Build Apply | 418de6c | dirty/漂移/未批准拒绝；preimage+applied 清单；失败不停手 |

## BB06 可选项（未实施，按计划标 not_supported）

- **Tier2 held_out**：无隔离实测+授权记录 → `not_supported`，不声称通过（M-9）。
- **代码 Fusion**：用户选 hunk/单 Agent 重写 + 独立 worktree 复验属授权路径；未授权 → `not_supported`。
- **BB-T15 真实 Deep 双模式**：真实 Deep 运行需预算授权记录；当前无记录 → **BLOCKED**（不自证）。
- Office 导出渲染实测（Mac 实测后锁依赖）与 Windows 导出子项：BLOCKED（D06/未实测）。

## 残留（与 Gate B-b 判定相关）

- BB03/04/05 无独立 RED commit（BB01/02 有；偏差同 D20/D21 记录，复审 P1-6 已核对 task-ledger）。
- /apply 在 Document run 上诚实 409（apply 需要 Build repo）。
- PDF 导出为 HTML 打印 PoC，未实测前 `not_supported`。
- web /exports 需要已存在 delivery 版本（先 /deliver execute）。

## 门禁

Gate B-b 复审 FAIL 后二次整改完毕（本轮修复全部 P0/P1：`_apply_impl` self. 修复、plan_hash 拒绝、review_depth 透传、CLI 五模式持久化、BUILD_APPLY_APPLIED/VERIFIED、审批绑定校验、冻结哈希守卫前置、Phase A 测试恢复、budget tokens 事实口径、导出跨格式一致、anchor_overlap Jaccard 修正），待 Gate B-b 第三轮独立审阅；预期 PARTIAL（BB-T15 真实 Deep、渲染实测、Windows 子项 BLOCKED）。
