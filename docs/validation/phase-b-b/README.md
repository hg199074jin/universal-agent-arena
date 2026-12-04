# Phase B-b 验收与门禁记录（V2.0b，2026-12-03）

分支 `feat/arena-v3-program`。计划：`docs/validation/program/phase-b-b-plan.md`（rev2.1）。
基线：`dbf849d` 360 OK → BB01 后 372 → BB02 后 382 → BB03/04/05 后 **393 OK** → Gate B-b 审阅 FAIL（4 P0+7 P1）→ 整改 `d3ff96c` 402 OK → 复审 FAIL（4 P0+6 P1）→ 二次整改 `be45215` 433 OK → 第三轮审阅 FAIL（0 P0+5 P1）→ 用户授权 Round-4 整改 `580dfbf` 450 OK → 第四轮审阅 FAIL（1 P1：/deliver delivery_id 遍历，D1）→ 用户授权 Round-5 整改 **`5ee6ac7` 455 OK**（协调者运行），待第五轮独立审阅。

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

- BB03/04/05 无独立 RED commit；BB01 RED `6976f9f`、BB02 RED `94bdc11`（task-ledger 已同步）。
- /apply 在 Document run 上诚实 409（apply 需要 Build repo）。
- PDF 导出为 HTML 打印 PoC，未实测前 `not_supported`。
- web /exports 需要已存在 delivery 版本（先 /deliver execute）。

## 门禁

Gate B-b：Round-4 五项 P1 RED→GREEN 于 `580dfbf`；Round-4 审阅新发现 D1（/deliver 遍历，P1）→ Round-5 于 `5ee6ac7` 关闭（共享校验器根因修复 + D2–D8）→ **第五轮审阅 PASS-closure，Gate B-b 最终 PARTIAL**（0 P0/0 P1；BB-T15 真实 Deep、Mac 渲染实测、Windows 子项 BLOCKED，D18/D06，集中 Phase F 补验）。
