# 交付报告 — Universal Agent Arena 运行 `20261206-040237-79b448e4`

> **状态：BLOCKED（冻结被运行器自身的完整性门禁拒绝）。**
> 四个 Agent 全部成功、匿名评审与证据核验全部完成、Deep 评审链跑完并记录了仲裁，
> 但 `freeze` 被拒绝，因此**没有冻结裁决、没有揭盲、没有官方交付版本**。
> 本报告中的实质结论来自已机器核验的证据，但**未经冻结**。

## 1. 运行事实

| 项 | 值 |
|---|---|
| run_id | `20261206-040237-79b448e4` |
| run root | `<SKILL_ROOT>` |
| 输入 | `<SKILL_WORK>/input`（3 个文件，382 字节） |
| 任务文件 | `<SKILL_WORK>/TASK.md`（冻结后未改动） |
| 配置 | `<ARENA_DATA>/deep-config.json`（显式 `--config`） |
| 冻结计划哈希 | `b43cdf4713bbec2b2666f0c51fa51b15f2397b9e85f49263993c015c38f769ef`（`arena plan` 预览值，`start` 时以 `--plan-hash` 绑定，通过） |
| workspace / strategy / depth | `Document` / `debate` / `Deep` |
| 参赛 CLI | 4 个（claude / codex / agy / opencode，本机已授权）；`max_concurrency=4` |
| Quorum | **4 请求 / 4 有效候选**，`partial_quorum=false`，允许排名 |
| Worker 状态 | 槽位 A、B、C、D 全部 `SUCCESS`，`eligible=true` |
| 盲态 | `SEALED`，`blind_compromised=false` |
| 当前状态 | 视图 `AWAITING_JUDGE` / 权威 `JUDGING`（运行器已正常退出） |

**四个 CLI 的执行状态：4/4 全部成功完成**（每槽一个 CLI）。
槽位↔CLI 的对应关系属于盲态信息，需 `reveal` 才能给出，而 `reveal` 以冻结为前置，故本次**无法提供映射**。

## 2. 实质结论（证据已机器核验）

### 2.1 有证据支持的差异

**差异 1 — 金额差 USD 2,000（事实）**

- 合同金额：`contract.md` 第 5 行 —— `Fee: USD 10,000.`
- 付款记录：`payments.csv` 第 2 行（唯一数据行，`row_id r1`）的 `amount_usd` 单元格 —— `P-001,2026-11-01,12000,INV-001,BT-9001`
- 差额：12,000 − 10,000 = **2,000 USD**；占合同金额 20.00%，占该笔付款 16.67%，付款为合同金额的 120.00%。

方向与幅度是两个引用值之间的算术结果，不含任何意图判断。

### 2.2 明确不可判定的事项（不是"没问题"，是"无记录"）

- **到期日不可计算，逾期不可判定。** `contract.md` 第 6 行：`Payment is due within 30 days of acceptance. The acceptance date is not recorded.`；`acceptance-note.txt` 第 1 行：`Acceptance note: no signature and no acceptance date are recorded in this synthetic set.` 30 天期限缺少起算日，2026-11-01 这笔付款**不能**被称为提前、按时或逾期。
- **付款与合同之间没有共同标识符。** `payments.csv` 没有 contract_id 列，`contract.md` 未引用 `INV-001` 或 `BT-9001`，也没有提供发票或银行单据。把 `P-001` 归属到 `SYN-SKILL-001` 只是"一个合同 + 一笔付款"的分析假设。
- **台账完整性未知。** 只有一个数据行，材料中没有任何关于台账完整性的声明，因此"合计已付"不能超出这一行来断言。
- **2,000 的成因未确立。** 材料中没有发票、修订/变更单、税费或费用表、贷项通知单、汇款通知或第二笔付款。
- **付款方向未确立。** 台账没有付款方/收款方或借贷方向列。

### 2.3 明确不做的推断

四个候选**均未**断言欺诈、挪用、故意多付、逾期、交付完成或收入错报。
对四份 `result.json` 的关键词扫描显示，`fraud / embezzlement / overpayment / overdue / misstatement / intentional` 等词**只出现在否定句与 limitation 中**。

## 3. 匿名评审与证据核验

- 评审顺序：`judge/baseline.md` 在读取任何候选文件**之前**写完（仅用 packet 的 index / task / input-manifest 与冻结输入本体）。
- 候选只通过 `judge/packet/candidate-{A,B,C,D}/` 阅读；`manifest.json`、`blind-map.json`、`progress-map.json`、`worker-runtime.json`、`workers/`、原始日志与真实 worker 工作区在冻结前**均未读取**。
- 证据核验：对**全部 31 条 finding、62 条 evidence ref** 执行
  `arena.py verify <run_id> --slot <A-D> --finding <id>`，结果
  **31/31 verified、62/62 verified，0 rejected、0 unresolved**（明细见 `judge/verification.md`）。
  核验内容包含：路径相对且在批准清单内、源文件 SHA-256 与冻结清单一致、引用原文确实出现在该文件、声明的行/行号确实包含该原文。
- 评审侧独立复算：输入哈希、12,000−10,000=2,000 及全部百分比、CSV 行/列语义。

### 评分（Document 审计量表：证据 30 / 准确 25 / 覆盖 20 / 边界 15 / 清晰 10）

| 排名 | 槽位 | 证据 | 准确 | 覆盖 | 边界 | 清晰 | 总分 | finding / ref |
|---|---|---|---|---|---|---|---|---|
| 1 | **A** | 29 | 24 | 19 | 15 | 8 | **95** | 10 / 16 |
| 2 | B | 28 | 24 | 17 | 15 | 9 | **93** | 6 / 17 |
| 3 | C | 27 | 23 | 19 | 14 | 8 | **91** | 12 / 19 |
| 4 | D | 24 | 23 | 13 | 14 | 7 | **81** | 3 / 10 |

**胜出槽位：A。** 但四个槽位在三个决定性结论上完全一致且引用全部通过核验；排名差异来自证据深度、覆盖粒度与置信度校准，而非核心对账的正确性。

主要扣分点（详见 staging 中的 verdict）：

- A：F-002 由单行文件推出"记录合计也是 12,000"（仅在文件内成立，已在 limitation 说明）；可读报告是一整段。
- B：台账完整性与"发票/银行单据缺失"只写在 limitation，没有成为 finding。
- C：`tests.commands[0]` 是散文式占位而非可复现命令；12 条 finding 存在重叠。
- D：把算术差标为 `kind=inference` 且 `confidence=1.0`，把"不可判定"标为 `fact`；没有"付款—合同无关联"finding、没有 risk finding；F1 的 `counter_evidence` 为空。

## 4. Deep 评审链：跑完了，但报告未完成

链路实际执行并落盘：`review/baseline/` → `review/claims/v1.json` → 5 份 `review/challenges/` → `review/correction/` → `review/claims/v2.json` → `review/judges/evidence_domain-seed1.json` + `review/l3l4/evidence-domain.json` → `review/arbitration/`。

- `deep.completed = true`，`evaluator_source = http_api`，**31/31 主张全部被回答**，`uncovered_claims = []`。
- 确定性层：`ref_checks = 62`、`tool_rounds = 62`，**27 条 verified / 4 条 unresolved**。
- `review/report.json` 仍为 `completed = false`，原因：

```
claims marked supported contradict deterministic evidence: C:F-03, D:F1, D:F2, D:F3
```

**这 4 条为什么 unresolved：** 它们的 evidence ref 没有绑定冻结锚点（`anchor_id = null` →
`anchor id does not resolve against the frozen dictionary`）。C:F-03 引用的是 CSV 表头行（冻结锚点字典里没有表头锚点，C 自己在 limitation 中指出了这一点）；D 的全部引用都没有携带 anchor id。模型判定它们 `supported`，而锚点层无法确认，运行器按设计视为矛盾并**拒绝让评审报告完成**。

**这 4 条事实上是否正确？** 是。评审侧用 `arena verify`（文件哈希 + 原文逐字出现 + 行/行号定位）复核，这 4 条涉及的引用**全部 verified**。因此这是**引用绑定缺陷**，不是事实错误——但我没有、也不会通过改判或改 oracle 来让门禁变绿。

## 5. 冻结尝试与结果

```
$ arena.py freeze 20261206-040237-79b448e4 --verdict <staging/verdict.md> --scorecard <staging/scorecard.json>
JudgePacketError: REVIEW_INCOMPLETE: review strategy requires completed Rule+Evidence review before freeze
```

冻结在写入任何文件之前就被拒绝：`judge/` 下**没有** `verdict.md`、`scorecard.json`、`freeze.json`。
随后已记录一条版本化升级（append-only，不改变任何结论）：

- `runs/20261206-040237-79b448e4/escalations/v1/record.json`，`trigger = deterministic_failure`，`version = 1`。

冻结门禁要求（`judge_packet.freeze_verdict`）：`review.completed` 为真、Deep 链完成、仲裁已记录、基线/仲裁/评审哈希可绑定、Evidence/Domain 评估器已回答全部必需主张且无未覆盖主张。本次唯一未满足的是第一条。

**未执行的动作：** 未 `reveal`（必须以冻结为前置）、未 `deliver`（需要冻结的胜出槽位）、未修改仓库、未 push/merge、未改全局配置、未改判任何主张。

## 6. 降级与限制（如实披露）

1. **无独立验收。** 四个槽位的 `judge/packet/candidate-*/verification.json` 均为
   `{"passed": false, "reason": "acceptance_argv_not_configured", "status": "NOT_VERIFIED"}`；
   冻结配置中 `acceptance_argv: null`，因此没有任何候选的工作被独立重跑。机器关卡只有 Schema 校验与上述 62 条证据核验。
2. **C 的 `tests` 为 `self_reported: true`**，不作为验收依据。
3. **裁决未冻结、未揭盲**：槽位↔CLI 映射、各槽位模型身份与路由均未知（设计上必须如此）。
4. 严重度与排名是评审的专业判断；算术、定位与文件哈希是机器核验的，排名本身没有第二位评审独立复核。
5. 已拟好的 verdict / scorecard 仅存在于 staging，**不是运行器的权威产物**：
   - `<SKILL_WORK>/verdict.md`
   - `<SKILL_WORK>/scorecard.json`

## 7. 证据索引

- 冻结输入（哈希与 `judge/packet/input-manifest.json` 逐字节一致）：
  `contract.md` `1eaa06d2…8cd2`、`payments.csv` `fab26d9e…d82b`、`acceptance-note.txt` `6311a8d2…dc8a1`
- 评审产物：`judge/baseline.md`、`judge/verification.md`、`judge/packet/`（含 `index.md`、`packet-hash.json`）
- 评审链：`review/report.json`、`review/claims/v1.json`、`review/claims/v2.json`、`review/arbitration/`
- 升级记录：`escalations/v1/record.json`

## 8. 需要用户裁定的事项

1. 是否接受本次运行为 BLOCKED，并把本报告 + staging 中的 verdict/scorecard 作为交付物（不冻结、不揭盲）。
2. 是否授权**新开一次运行**以获得可冻结/可揭盲的结果：
   - `--strategy race --review-depth Standard`（无评审链，冻结不再要求 `review.completed`）；或
   - 保持 `Deep`，但在任务中要求 worker 为每条 evidence ref 绑定冻结锚点（避免本次的 unresolved 锚点冲突）。
3. `unresolved`（锚点缺失）是否应当与模型的 `supported` 判定构成"矛盾"，属于运行器设计问题；本次未修改仓库任何文件。
